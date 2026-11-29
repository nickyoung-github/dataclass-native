// Parquet files of the structs which dataclass-native generates, written and read with Arrow C++: as Python's
// to_parquet and from_parquet write and read them. To copy from: dataclass-native has no need of Arrow C++, so has
// none of this. Written for Arrow C++ 26: before 24, FileReader::ReadTable is given the table to fill.
#pragma once

#include <filesystem>
#include <memory>
#include <span>
#include <stdexcept>
#include <string>
#include <vector>

#include <arrow/api.h>
#include <arrow/c/bridge.h>
#include <arrow/io/file.h>
#include <parquet/arrow/reader.h>
#include <parquet/arrow/writer.h>
#include <parquet/properties.h>

// Whose namespace is dataclass_native::arrow: Arrow C++'s is ::arrow
#include "dataclass_native/arrow.hpp"

namespace parquet_files
{
    namespace native = dataclass_native::arrow;

    template <class T>
    T checked(::arrow::Result<T> result)
    {
        if (!result.ok())
            throw std::runtime_error(result.status().ToString());
        return std::move(result).ValueUnsafe();
    }

    inline void checked(const ::arrow::Status& status)
    {
        if (!status.ok())
            throw std::runtime_error(status.ToString());
    }

    // The name of a class's file: its tag, with what is not a letter, digit or one of "_.-~" as %XX
    inline std::string file_name(std::string_view tag)
    {
        constexpr std::string_view digits = "0123456789ABCDEF";
        std::string name;
        for (const char c : tag)
        {
            const auto byte = static_cast<unsigned char>(c);
            if (std::isalnum(byte) || std::string_view("_.-~").find(c) != std::string_view::npos)
                name += c;
            else
                name += {'%', digits[byte >> 4], digits[byte & 15]};
        }
        return name + ".parquet";
    }

    // Writes a table, which Arrow C++ takes without copying it
    inline void write(native::Table& table, const std::filesystem::path& path)
    {
        const auto batch = checked(::arrow::ImportRecordBatch(&table.array, &table.schema));
        const auto imported = checked(::arrow::Table::FromRecordBatches({batch}));
        const auto file = checked(::arrow::io::FileOutputStream::Open(path.string()));
        // With its Arrow schema, as pyarrow writes it, so that it is read as the types it was written from
        const auto properties = parquet::ArrowWriterProperties::Builder().store_schema()->build();
        checked(parquet::arrow::WriteTable(*imported, ::arrow::default_memory_pool(), file,
                                           parquet::DEFAULT_MAX_ROW_GROUP_LENGTH,
                                           parquet::default_writer_properties(), properties));
        checked(file->Close());
    }

    // root.parquet, and a file in shared/ for each class which the objects may share
    template <class T>
    void to_parquet(std::span<const T> objects, const std::filesystem::path& directory)
    {
        native::Tables tables = native::to_arrow<T>(objects);
        std::filesystem::create_directories(directory);
        write(tables.root, directory / "root.parquet");
        for (auto& [tag, table] : tables.shared)
        {
            std::filesystem::create_directories(directory / "shared");
            write(table, directory / "shared" / file_name(tag));
        }
    }

    // A file's table, as dataclass-native reads it, and the tag of the class it is of
    struct Read
    {
        native::Table table;
        std::string tag;
    };

    inline Read read(const std::filesystem::path& path)
    {
        const auto file = checked(::arrow::io::ReadableFile::Open(path.string()));
        const auto reader = checked(parquet::arrow::OpenFile(file, ::arrow::default_memory_pool()));
        const std::shared_ptr<::arrow::Table> table = checked(reader->ReadTable());
        // As one array, which is what is read from
        const auto batch = checked(table->CombineChunksToBatch());
        Read result;
        checked(::arrow::ExportRecordBatch(*batch, &result.table.array, &result.table.schema));
        if (const auto metadata = table->schema()->metadata())
            result.tag = metadata->Get(std::string(native::tag_key)).ValueOr("");
        return result;
    }

    template <class T>
    std::vector<T> from_parquet(const std::filesystem::path& directory)
    {
        const Read root = read(directory / "root.parquet");
        std::vector<Read> files;
        if (std::filesystem::exists(directory / "shared"))
            for (const auto& entry : std::filesystem::directory_iterator(directory / "shared"))
                if (entry.path().extension() == ".parquet")
                    files.push_back(read(entry.path()));
        std::vector<native::SharedTable> shared;
        for (const Read& file : files)
            shared.push_back({file.tag, &file.table.schema, &file.table.array});
        return native::from_arrow<T>(root.table.schema, root.table.array, shared);
    }
} // namespace parquet_files
