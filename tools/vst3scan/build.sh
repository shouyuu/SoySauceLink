#!/bin/sh
# Builds vst3scan (universal binary) against the VST3 SDK.
# VST3_SDK: path to the VST3 SDK (required).
set -e
HERE=$(cd "$(dirname "$0")" && pwd)
SDK="${VST3_SDK:?set VST3_SDK to the path of the VST3 SDK}"
cd "$SDK"  # SDK sources are given relative to here, so paths with spaces stay intact
clang++ -std=c++17 -O2 -fobjc-arc -arch arm64 -arch x86_64 -I. -DRELEASE=1 \
  "$HERE/vst3scan.cpp" \
  pluginterfaces/base/funknown.cpp \
  pluginterfaces/base/coreiids.cpp \
  public.sdk/source/vst/hosting/module.cpp \
  public.sdk/source/vst/hosting/module_mac.mm \
  public.sdk/source/vst/hosting/hostclasses.cpp \
  public.sdk/source/vst/hosting/pluginterfacesupport.cpp \
  public.sdk/source/vst/utility/stringconvert.cpp \
  public.sdk/source/vst/vstinitiids.cpp \
  public.sdk/source/common/commonstringconvert.cpp \
  public.sdk/source/common/memorystream.cpp \
  -framework Foundation -framework CoreFoundation -o "$HERE/vst3scan"
echo "built: $HERE/vst3scan"
