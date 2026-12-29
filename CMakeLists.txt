cmake_minimum_required(VERSION 3.20)
project(fourd_python LANGUAGES C)

option(FOURD_SANITIZE "Build with the address and undefined behaviour sanitizers" OFF)

find_package(Python 3.10 REQUIRED COMPONENTS Interpreter Development.Module ${SKBUILD_SABI_COMPONENT})
find_package(OpenSSL REQUIRED)

set(LIB4D third_party/SQLlib_4D/lib4d_sql)
set(LIB4D_SOURCES
  ${LIB4D}/base64.c
  ${LIB4D}/communication.c
  ${LIB4D}/fourd.c
  ${LIB4D}/fourd_interne.c
  ${LIB4D}/fourd_type.c
  ${LIB4D}/sqlstate.c
  ${LIB4D}/utils.c
)
if(NOT EXISTS ${CMAKE_CURRENT_SOURCE_DIR}/${LIB4D}/fourd.h)
  message(FATAL_ERROR "SQLlib_4D is missing: run git submodule update --init")
endif()

set(SOURCES src/fourd/_native.c src/fourd/_wire.c ${LIB4D_SOURCES})
if(DEFINED SKBUILD_SABI_VERSION AND NOT "${SKBUILD_SABI_VERSION}" STREQUAL "")
  python_add_library(_native MODULE WITH_SOABI USE_SABI ${SKBUILD_SABI_VERSION} ${SOURCES})
else()
  python_add_library(_native MODULE WITH_SOABI ${SOURCES})
endif()

target_include_directories(_native PRIVATE ${LIB4D})
target_compile_definitions(_native PRIVATE FOURD_WITH_TLS)
target_link_libraries(_native PRIVATE OpenSSL::SSL OpenSSL::Crypto)
set_target_properties(_native PROPERTIES C_STANDARD 99 C_VISIBILITY_PRESET hidden)

# The module exports its init function and nothing else, neither the library's
# names nor those of a static OpenSSL.
if(APPLE)
  target_link_options(_native PRIVATE "LINKER:-exported_symbol,_PyInit__native")
elseif(UNIX)
  target_link_options(_native PRIVATE "LINKER:--version-script=${CMAKE_CURRENT_SOURCE_DIR}/src/fourd/_native.map")
  set_property(TARGET _native APPEND PROPERTY LINK_DEPENDS ${CMAKE_CURRENT_SOURCE_DIR}/src/fourd/_native.map)
endif()

if(WIN32)
  target_link_libraries(_native PRIVATE ws2_32 crypt32)
endif()
if(MSVC)
  target_compile_definitions(_native PRIVATE _CRT_SECURE_NO_WARNINGS)
  target_compile_options(_native PRIVATE /W3)
else()
  target_compile_options(_native PRIVATE -Wall -Wextra -Wno-unused-parameter)
endif()
if(FOURD_SANITIZE)
  target_compile_options(_native PRIVATE -g -O1 -fno-omit-frame-pointer -fsanitize=address,undefined -fno-sanitize-recover=undefined)
  target_link_options(_native PRIVATE -fsanitize=address,undefined)
endif()

install(TARGETS _native LIBRARY DESTINATION fourd COMPONENT fourd)
