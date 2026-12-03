// The documented KT_starbucks / KT_starbucks_Secure flow (docs/teardown.md, spec/portals.md),
// ported from Sources/freepass-wifi.swift. Nothing else is handled.
#pragma once
#include <cstddef>
#include <cstdint>
#include <string>

struct PortalInfo {
    const char* ssid;
    const char* id;  // log `joined.portal`
};

// Byte-for-byte match against the claimed SSIDs; null when the SSID is not one of them.
const PortalInfo* portal_for(const uint8_t* ssid, size_t length);

// "Is the connection that started this join still the current one?"
class Claim {
public:
    virtual bool held() const = 0;

protected:
    ~Claim() = default;
};

struct Handled {
    bool keep;  // false when the connection was lost meanwhile: the caller must not mark it settled
    std::string summary;
};

// One join, from the notification to the outcome (and the browser fallback).
Handled handle_join(const PortalInfo& portal, double notified_ms, uint32_t ifindex, const Claim& claim);
