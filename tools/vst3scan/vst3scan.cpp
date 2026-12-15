// vst3scan: print the audio-effect classes of one VST3 bundle and their parameters as JSON.
//
//   vst3scan <path/to/Plugin.vst3>
//
// For each "Audio Module Class" it reports the class ID in Studio One/Studio Pro's form
// ({XXXXXXXX-XXXX-XXXX-XXXX-XXXXXXXXXXXX}, bytes in order), name, vendor, sub-categories and
// every controller parameter (id, title, units, step count, flags, default). Studio Pro refers
// to a VST3 parameter as "vstp<id>". Run one bundle per process: a misbehaving plug-in can only
// take down its own scan.

#include "pluginterfaces/base/funknown.h"
#include "pluginterfaces/vst/ivstaudioprocessor.h"
#include "pluginterfaces/vst/ivstcomponent.h"
#include "pluginterfaces/vst/ivsteditcontroller.h"
#include "pluginterfaces/vst/ivstmessage.h"
#include "public.sdk/source/vst/hosting/hostclasses.h"
#include "public.sdk/source/vst/hosting/module.h"
#include "public.sdk/source/common/memorystream.h"
#include "public.sdk/source/vst/utility/stringconvert.h"

#include <cstdio>
#include <iostream>
#include <sstream>
#include <string>

using namespace Steinberg;
using namespace Steinberg::Vst;

namespace {

std::string jsonEscape(const std::string& s) {
  std::string out;
  for (unsigned char c : s) {
    switch (c) {
      case '"': out += "\\\""; break;
      case '\\': out += "\\\\"; break;
      case '\n': out += "\\n"; break;
      case '\r': out += "\\r"; break;
      case '\t': out += "\\t"; break;
      default:
        if (c < 0x20) {
          char buf[8];
          std::snprintf(buf, sizeof buf, "\\u%04x", c);
          out += buf;
        } else {
          out += static_cast<char>(c);
        }
    }
  }
  return out;
}

std::string studioGuid(const VST3::UID& uid) {
  const auto& d = uid.data();
  char buf[40];
  std::snprintf(buf, sizeof buf, "{%02X%02X%02X%02X-%02X%02X-%02X%02X-%02X%02X-%02X%02X%02X%02X%02X%02X}",
                (uint8)d[0], (uint8)d[1], (uint8)d[2], (uint8)d[3], (uint8)d[4], (uint8)d[5], (uint8)d[6],
                (uint8)d[7], (uint8)d[8], (uint8)d[9], (uint8)d[10], (uint8)d[11], (uint8)d[12], (uint8)d[13],
                (uint8)d[14], (uint8)d[15]);
  return buf;
}

std::string str(const String128 s) { return StringConvert::convert(s); }

// Writes the parameters of an initialized controller.
void writeParams(std::ostream& out, IEditController* controller) {
  out << "\"params\":[";
  int32 count = controller->getParameterCount();
  for (int32 i = 0; i < count; ++i) {
    ParameterInfo info{};
    if (controller->getParameterInfo(i, info) != kResultOk) continue;
    if (i) out << ",";
    out << "{\"id\":" << info.id << ",\"title\":\"" << jsonEscape(str(info.title)) << "\",\"short\":\""
        << jsonEscape(str(info.shortTitle)) << "\",\"units\":\"" << jsonEscape(str(info.units))
        << "\",\"steps\":" << info.stepCount << ",\"flags\":" << info.flags
        << ",\"default\":" << info.defaultNormalizedValue << "}";
  }
  out << "]";
}

}  // namespace

int main(int argc, char** argv) {
  if (argc < 2) {
    std::cerr << "usage: vst3scan <Plugin.vst3>\n";
    return 2;
  }
  std::string error;
  auto module = VST3::Hosting::Module::create(argv[1], error);
  if (!module) {
    std::cout << "{\"path\":\"" << jsonEscape(argv[1]) << "\",\"error\":\"" << jsonEscape(error) << "\"}\n";
    return 1;
  }

  HostApplication host;
  auto factory = module->getFactory();

  std::ostringstream out;
  out << "{\"path\":\"" << jsonEscape(argv[1]) << "\",\"classes\":[";
  bool first = true;
  for (auto& ci : factory.classInfos()) {
    if (ci.category() != kVstAudioEffectClass) continue;
    if (!first) out << ",";
    first = false;
    out << "{\"cid\":\"" << studioGuid(ci.ID()) << "\",\"name\":\"" << jsonEscape(ci.name()) << "\",\"vendor\":\""
        << jsonEscape(ci.vendor()) << "\",\"sub\":\"" << jsonEscape(ci.subCategoriesString()) << "\",";

    auto component = factory.createInstance<IComponent>(ci.ID());
    if (!component || component->initialize(&host) != kResultOk) {
      out << "\"error\":\"component init failed\"}";
      continue;
    }
    IPtr<IEditController> controller = FUnknownPtr<IEditController>(component);
    bool separate = false;
    if (!controller) {
      TUID cid;
      if (component->getControllerClassId(cid) == kResultOk) {
        controller = factory.createInstance<IEditController>(VST3::UID::fromTUID(cid));
        if (controller && controller->initialize(&host) == kResultOk)
          separate = true;
        else
          controller = nullptr;
      }
    }
    if (!controller) {
      out << "\"error\":\"no edit controller\"}";
      component->terminate();
      continue;
    }
    // Many controllers (UAD, iZotope, IK, ...) only build their parameter list once they are
    // connected to the component, the component is set up and active, and the controller has
    // received the component state. Do what a host does before asking for parameters.
    FUnknownPtr<IConnectionPoint> compCP(component), ctrlCP(controller);
    bool connected = separate && compCP && ctrlCP;
    if (connected) {
      compCP->connect(ctrlCP);
      ctrlCP->connect(compCP);
    }
    FUnknownPtr<IAudioProcessor> processor(component);
    if (processor) {
      ProcessSetup setup{kRealtime, kSample32, 512, 48000.0};
      processor->setupProcessing(setup);
    }
    component->setActive(true);
    if (separate) {
      MemoryStream state;
      if (component->getState(&state) == kResultOk) {
        state.seek(0, IBStream::kIBSeekSet, nullptr);
        controller->setComponentState(&state);
      }
    }
    writeParams(out, controller);
    out << "}";
    component->setActive(false);
    if (connected) {
      compCP->disconnect(ctrlCP);
      ctrlCP->disconnect(compCP);
    }
    if (separate) controller->terminate();
    component->terminate();
  }
  out << "]}\n";
  std::cout << out.str();
  return 0;
}
