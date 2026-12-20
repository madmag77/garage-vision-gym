import Foundation

/// Core's timestamps: ISO 8601 UTC with milliseconds, e.g. "2026-11-21T17:58:00.000Z" (`timeutil.iso`).
enum Timestamp {
  static func date(_ text: String?) -> Date? {
    guard let text else { return nil }
    if let date = try? Date(text, strategy: Date.ISO8601FormatStyle(includingFractionalSeconds: true)) {
      return date
    }
    return try? Date(text, strategy: Date.ISO8601FormatStyle())
  }

  /// Whole minutes from one timestamp to another, rounded down; nil if either is missing or unreadable.
  static func minutes(from start: String?, to end: String?) -> Int? {
    guard let start = date(start), let end = date(end) else { return nil }
    return max(0, Int(end.timeIntervalSince(start) / 60))
  }
}
