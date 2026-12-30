import SwiftUI
import WidgetKit

struct InboxAppearance: Decodable {
    let mode: String
    let material: String
    let light: [String: [UInt8]]
    let dark: [String: [UInt8]]

    static let standard = Self(mode: "auto", material: "glass", light: [:], dark: [:])

    static func read() -> Self {
        let value = CFPreferencesCopyAppValue(WidgetContract.appearanceKey as CFString, WidgetContract.preferencesDomain as CFString)
        guard let bytes = value as? Data, let appearance = try? JSONDecoder().decode(Self.self, from: bytes) else { return .standard }
        return appearance
    }

    func scheme(for system: ColorScheme) -> ColorScheme {
        switch mode {
        case "light": .light
        case "dark": .dark
        default: system
        }
    }

    func channels(_ role: String, for scheme: ColorScheme) -> [UInt8]? {
        let values = scheme == .dark ? dark : light
        guard let rgba = values[role], rgba.count == 4 else { return nil }
        return rgba
    }
}

private func color(_ rgba: [UInt8]) -> Color {
    Color(.sRGB, red: Double(rgba[0]) / 255, green: Double(rgba[1]) / 255,
          blue: Double(rgba[2]) / 255, opacity: Double(rgba[3]) / 255)
}

struct WidgetInk {
    let appearance: InboxAppearance
    let scheme: ColorScheme
    let usesPalette: Bool

    func tone(_ role: String, default fallback: Color) -> Color {
        guard usesPalette else { return fallback }
        return appearance.channels(role, for: scheme).map(color) ?? fallback
    }

    private var foreground: [UInt8] {
        appearance.channels("ink", for: scheme) ?? (scheme == .dark ? [242,242,244,255] : [22,22,24,255])
    }
    var primary: Color { usesPalette ? color(foreground) : .primary }
    var secondary: Color { text("sub", light: [82,80,75,255], dark: [176,175,181,255], weight: 0.82) }
    var meta: Color { text("meta", light: [100,98,93,255], dark: [157,156,164,255], weight: 0.44) }
    var line: Color { tone("hair", default: Color.primary.opacity(scheme == .dark ? 0.155 : 0.13)) }

    private func text(_ role: String, light: [UInt8], dark: [UInt8], weight: Double) -> Color {
        guard usesPalette else { return .secondary }
        let channels = appearance.channels(role, for: scheme) ?? (scheme == .dark ? dark : light)
        guard appearance.material == "glass" else { return color(channels) }
        let ink = foreground
        let alpha = Double(channels[3]) * weight + Double(ink[3]) * (1 - weight)
        guard alpha > 0 else { return .clear }
        var mix = ink
        for channel in 0..<3 {
            let sum = Double(channels[channel]) * Double(channels[3]) * weight
                    + Double(ink[channel]) * Double(ink[3]) * (1 - weight)
            mix[channel] = UInt8(clamping: Int((sum / alpha).rounded()))
        }
        mix[3] = UInt8(clamping: Int(alpha.rounded()))
        return color(mix)
    }

    func source(_ key: String) -> Color {
        guard usesPalette else { return .secondary }
        let fallback: Color
        switch (key, scheme) {
        case ("gitlab", .dark): fallback = Color(red: 0.81, green: 0.60, blue: 0.47)
        case ("gitlab", _): fallback = Color(red: 0.60, green: 0.34, blue: 0.23)
        case ("jira", .dark): fallback = Color(red: 0.60, green: 0.67, blue: 0.80)
        case ("jira", _): fallback = Color(red: 0.32, green: 0.41, blue: 0.55)
        case ("calendar", .dark): fallback = Color(red: 0.60, green: 0.71, blue: 0.65)
        case ("calendar", _): fallback = Color(red: 0.33, green: 0.44, blue: 0.38)
        default: fallback = secondary
        }
        return tone(key, default: fallback)
    }
}

struct InboxMaterial: View {
    @Environment(\.accessibilityReduceTransparency) private var opaque
    @Environment(\.colorSchemeContrast) private var contrast
    let ink: WidgetInk

    var body: some View {
        let dark = ink.scheme == .dark
        let base = dark ? Color(red: 0.125, green: 0.125, blue: 0.14) : Color(red: 0.97, green: 0.965, blue: 0.95)
        let solid = ink.tone("solid", default: base)
        if opaque || contrast == .increased || ink.appearance.material == "matte" {
            solid
        } else {
            ZStack {
                Rectangle().fill(.ultraThinMaterial)
                ink.tone("widget_glass", default: base.opacity(dark ? 0.81 : 0.79)).opacity(dark ? 0.66 : 0.78)
                solid.opacity(0.24)
                LinearGradient(stops: [
                    .init(color: .white.opacity(dark ? 0.09 : 0.22), location: 0),
                    .init(color: .clear, location: 0.24),
                    .init(color: .clear, location: 0.80),
                    .init(color: .white.opacity(dark ? 0.03 : 0.10), location: 1)
                ], startPoint: .topLeading, endPoint: .bottomTrailing)
            }
        }
    }
}
