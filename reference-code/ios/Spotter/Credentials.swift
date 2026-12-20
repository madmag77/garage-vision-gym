import ComposableArchitecture
import CustomDump
import Foundation
import Security

/// Where core is and the bearer token it wants. Lives in the Keychain only: app state holds a `Connection`, which
/// has no token.
struct Credentials: Codable, Equatable, Sendable {
  var server: URL
  var token: String
}

/// Whatever prints a `Credentials` (logs, `dump`, TCA's diffs) shows the token's last 4 characters only.
extension Credentials: CustomStringConvertible, CustomDebugStringConvertible, CustomDumpReflectable {
  var description: String { "Credentials(server: \(server), token: ••••\(token.suffix(4)))" }
  var debugDescription: String { description }
  var customDumpMirror: Mirror { Mirror(reflecting: description) }
}

/// What the app shows about the stored credentials: the server and the token's last 4 characters, never the token.
struct Connection: Equatable, Sendable {
  var server: URL
  var tokenLast4: String

  init(server: URL, tokenLast4: String) {
    self.server = server
    self.tokenLast4 = tokenLast4
  }

  init(_ credentials: Credentials) {
    self.init(server: credentials.server, tokenLast4: String(credentials.token.suffix(4)))
  }
}

/// The Keychain item: one generic password holding the JSON of `Credentials`.
///
/// `AfterFirstUnlockThisDeviceOnly`: Siri runs the intents while the phone is locked, so the item must be readable
/// then (after the first unlock since boot), and it never leaves this phone in a backup.
enum KeychainStore {
  static let service = "spotter.credentials"
  static let account = "core"

  struct Failure: Error, Equatable {
    var status: OSStatus
  }

  static var baseQuery: [String: Any] {
    [
      kSecClass as String: kSecClassGenericPassword,
      kSecAttrService as String: service,
      kSecAttrAccount as String: account,
    ]
  }

  static func addQuery(for data: Data) -> [String: Any] {
    var query = baseQuery
    query[kSecValueData as String] = data
    query[kSecAttrAccessible as String] = kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly
    return query
  }

  static func load() -> Credentials? {
    var query = baseQuery
    query[kSecReturnData as String] = true
    query[kSecMatchLimit as String] = kSecMatchLimitOne
    var result: AnyObject?
    guard SecItemCopyMatching(query as CFDictionary, &result) == errSecSuccess, let data = result as? Data
    else { return nil }
    return try? JSONDecoder().decode(Credentials.self, from: data)
  }

  static func save(_ credentials: Credentials) throws {
    let data = try JSONEncoder().encode(credentials)
    // Update in place: deleting first could lose working credentials if the add then failed.
    let update: [String: Any] = [
      kSecValueData as String: data,
      kSecAttrAccessible as String: kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly,
    ]
    var status = SecItemUpdate(baseQuery as CFDictionary, update as CFDictionary)
    if status == errSecItemNotFound {
      status = SecItemAdd(addQuery(for: data) as CFDictionary, nil)
    }
    guard status == errSecSuccess else { throw Failure(status: status) }
  }

  static func clear() throws {
    let status = SecItemDelete(baseQuery as CFDictionary)
    guard status == errSecSuccess || status == errSecItemNotFound else { throw Failure(status: status) }
  }
}

@DependencyClient
struct CredentialsClient: Sendable {
  /// The stored credentials, or nil when there are none (or the Keychain can't be read).
  var load: @Sendable () -> Credentials? = { nil }
  var save: @Sendable (_ credentials: Credentials) throws -> Void
  var clear: @Sendable () throws -> Void
}

extension CredentialsClient: DependencyKey {
  static let liveValue = CredentialsClient(
    load: { KeychainStore.load() },
    save: { try KeychainStore.save($0) },
    clear: { try KeychainStore.clear() })

  static let testValue = CredentialsClient()
}

extension DependencyValues {
  var credentialsClient: CredentialsClient {
    get { self[CredentialsClient.self] }
    set { self[CredentialsClient.self] = newValue }
  }
}
