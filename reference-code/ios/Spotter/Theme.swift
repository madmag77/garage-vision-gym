import SwiftUI

extension Color {
  /// 0xRRGGBB, so the palette reads like the mockups' CSS.
  init(hex: UInt32) {
    self.init(.sRGB, red: Double((hex >> 16) & 0xFF) / 255, green: Double((hex >> 8) & 0xFF) / 255,
              blue: Double(hex & 0xFF) / 255, opacity: 1)
  }
}

/// The mockups' palette (docs: the Claude Design mockup, "Spotter iPhone screens"), dark only.
enum Theme {
  static let bg = Color(hex: 0x0B0D10)
  static let panel = Color(hex: 0x161A20)
  static let line = Color(hex: 0x2A3240)
  static let text = Color(hex: 0xF2F4F7)
  static let dim = Color(hex: 0x9AA3B0)
  static let accent = Color(hex: 0x3DDC84)
  /// Text on the accent colour.
  static let onAccent = Color(hex: 0x06140C)
  static let okPanel = Color(hex: 0x10261A)
  static let okText = Color(hex: 0xBFF5D6)
  static let dangerText = Color(hex: 0xFF7A7E)
  static let dangerLine = Color(hex: 0x5A2326)
  static let warnPanel = Color(hex: 0x3A2A08)
  static let warnText = Color(hex: 0xFFCF6B)
  /// The dashboard's notice pill (`--warn`).
  static let notice = Color(hex: 0xFFB020)
}

/// A system font of the mockup's point size that still grows and shrinks with Dynamic Type.
struct ScaledFont: ViewModifier {
  @ScaledMetric private var size: CGFloat
  private let weight: Font.Weight

  init(size: CGFloat, weight: Font.Weight, relativeTo style: Font.TextStyle) {
    _size = ScaledMetric(wrappedValue: size, relativeTo: style)
    self.weight = weight
  }

  func body(content: Content) -> some View {
    content.font(.system(size: size, weight: weight)).monospacedDigit()
  }
}

extension View {
  func scaledFont(_ size: CGFloat, _ weight: Font.Weight = .regular,
                  relativeTo style: Font.TextStyle = .body) -> some View {
    modifier(ScaledFont(size: size, weight: weight, relativeTo: style))
  }
}

/// The small upper-case labels ("DASHBOARD LINK", "WORKOUT", "TODAY").
struct SectionLabel: View {
  let text: String
  var size: CGFloat = 13
  var tracking: CGFloat = 1.04

  var body: some View {
    Text(text.uppercased())
      .scaledFont(size, .semibold, relativeTo: .caption)
      .tracking(tracking)
      .foregroundStyle(Theme.dim)
  }
}

/// The accent-filled main action (Save, End set).
struct FilledButtonStyle: ButtonStyle {
  var height: CGFloat = 60

  func makeBody(configuration: Configuration) -> some View {
    Filled(configuration: configuration, height: height)
  }

  private struct Filled: View {
    let configuration: ButtonStyleConfiguration
    let height: CGFloat
    @Environment(\.isEnabled) private var isEnabled

    var body: some View {
      configuration.label
        .scaledFont(20, .heavy)
        .foregroundStyle(Theme.onAccent)
        .frame(maxWidth: .infinity, minHeight: height)
        .background(Theme.accent, in: RoundedRectangle(cornerRadius: 18, style: .continuous))
        .opacity(!isEnabled ? 0.4 : configuration.isPressed ? 0.8 : 1)
    }
  }
}

/// The outlined secondary actions (Test connection, Change exercise, End workout).
struct OutlinedButtonStyle: ButtonStyle {
  var height: CGFloat = 52
  var radius: CGFloat = 16
  var size: CGFloat = 17
  var textColor: Color = Theme.text
  var border: Color = Theme.line

  func makeBody(configuration: Configuration) -> some View {
    Styled(configuration: configuration, style: self)
  }

  private struct Styled: View {
    let configuration: ButtonStyleConfiguration
    let style: OutlinedButtonStyle
    @Environment(\.isEnabled) private var isEnabled

    var body: some View {
      configuration.label
        .scaledFont(style.size, .bold)
        .foregroundStyle(style.textColor)
        .multilineTextAlignment(.center)
        .frame(maxWidth: .infinity, minHeight: style.height)
        .background(Theme.panel, in: RoundedRectangle(cornerRadius: style.radius, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: style.radius, style: .continuous).stroke(style.border, lineWidth: 2))
        .opacity(!isEnabled ? 0.4 : configuration.isPressed ? 0.7 : 1)
    }
  }
}

/// The round gear button that opens setup.
struct GearButton: View {
  let action: () -> Void

  var body: some View {
    Button(action: action) {
      Image(systemName: "gearshape")
        .font(.system(size: 20, weight: .medium))
        .foregroundStyle(Theme.dim)
        .frame(width: 44, height: 44)
        .background(Theme.panel, in: Circle())
    }
    .accessibilityLabel("Settings")
  }
}
