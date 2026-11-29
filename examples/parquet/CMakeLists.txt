cmake_minimum_required(VERSION 3.25)
project(orders LANGUAGES CXX)

# Arrow C++, with Parquet: installed by you, e.g. `brew install apache-arrow`, `apt install libparquet-dev` from
# Apache's repository, or `vcpkg install arrow[parquet]`. dataclass-native does not depend on it.
find_package(Arrow REQUIRED)
find_package(Parquet REQUIRED)

# Python generates the header, and says where dataclass-native's own are: the program does not use it
find_package(Python REQUIRED COMPONENTS Interpreter)
execute_process(
  COMMAND "${Python_EXECUTABLE}" -m dataclass_native include-dir
  OUTPUT_STRIP_TRAILING_WHITESPACE OUTPUT_VARIABLE dataclass_native_INCLUDE_DIR COMMAND_ERROR_IS_FATAL ANY)
set(generated "${CMAKE_CURRENT_BINARY_DIR}/generated")
execute_process(
  COMMAND "${CMAKE_COMMAND}" -E env "PYTHONPATH=${CMAKE_SOURCE_DIR}/src"
          "${Python_EXECUTABLE}" -m dataclass_native generate cpp --package shop --out "${generated}"
  COMMAND_ERROR_IS_FATAL ANY)

add_executable(orders main.cpp)
target_compile_features(orders PRIVATE cxx_std_20)
target_include_directories(orders PRIVATE "${generated}" "${dataclass_native_INCLUDE_DIR}")
target_link_libraries(orders PRIVATE Arrow::arrow_shared Parquet::parquet_shared)
