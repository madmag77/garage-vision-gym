import Foundation

/// What the iPhone tells the Watch about the server: these credentials, or forget them.
enum CredentialsUpdate: Equatable, Sendable {
  case set(Credentials)
  case forget
}

/// The WatchConnectivity application context both apps read (spec 2026-12-03 §1, Credentials). One key, `credentials`:
/// the JSON of `Credentials`, or empty data for "forget". An explicit empty entry, because an empty context is no
/// reliable message. A context without the key was never sent and changes nothing.
enum PhoneLink {
  static let key = "credentials"

  static func context(for credentials: Credentials?) -> [String: Any] {
    guard let credentials, let data = try? JSONEncoder().encode(credentials) else { return [key: Data()] }
    return [key: data]
  }

  static func update(from context: [String: Any]) -> CredentialsUpdate? {
    guard let data = context[key] as? Data else { return nil }
    if data.isEmpty { return .forget }
    guard let credentials = try? JSONDecoder().decode(Credentials.self, from: data) else { return nil }
    return .set(credentials)
  }
}

extension CredentialsClient {
  /// `base`, except that every save and clear that succeeds is also handed to the Watch (`link`). The iPhone app uses
  /// it, so setup and Disconnect reach the Watch without the reducer knowing.
  static func handingOffToWatch(_ base: CredentialsClient,
                                link: @escaping @Sendable (Credentials?) -> Void) -> CredentialsClient {
    CredentialsClient(
      load: base.load,
      save: { credentials in
        try base.save(credentials)
        link(credentials)
      },
      clear: {
        try base.clear()
        link(nil)
      })
  }
}
