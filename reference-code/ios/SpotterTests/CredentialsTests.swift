import CustomDump
import XCTest

final class CredentialsTests: XCTestCase {
  func testTheConnectionKeepsOnlyTheTokensLastFourCharacters() {
    let connection = Connection(Credentials(server: URL(string: "http://gym-box.local:8090")!,
                                            token: "0123456789abcdef"))
    XCTAssertEqual(connection.tokenLast4, "cdef")
    XCTAssertEqual(connection.server, URL(string: "http://gym-box.local:8090")!)
  }

  /// Siri reads the item while the phone is locked; it never leaves the phone.
  func testTheKeychainItemIsReadableAfterFirstUnlockOnThisDeviceOnly() {
    let query = KeychainStore.addQuery(for: Data("{}".utf8))
    XCTAssertEqual(query[kSecAttrAccessible as String] as? String,
                   kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly as String)
    XCTAssertEqual(query[kSecClass as String] as? String, kSecClassGenericPassword as String)
    XCTAssertEqual(query[kSecAttrService as String] as? String, "spotter.credentials")
    XCTAssertEqual(query[kSecAttrAccount as String] as? String, "core")
    XCTAssertEqual(query[kSecValueData as String] as? Data, Data("{}".utf8))
  }

  func testCredentialsRoundTripThroughJSON() throws {
    let credentials = Credentials(server: URL(string: "http://gym-box.local:8090")!, token: "abc")
    let data = try JSONEncoder().encode(credentials)
    XCTAssertEqual(try JSONDecoder().decode(Credentials.self, from: data), credentials)
  }

  func testCredentialsNeverPrintTheirToken() {
    let credentials = Credentials(server: URL(string: "http://gym-box.local:8090")!, token: "0123456789abcdef")
    var dumped = ""
    customDump(credentials, to: &dumped)
    for text in [String(describing: credentials), String(reflecting: credentials), dumped] {
      XCTAssertFalse(text.contains("0123456789abcdef"), text)
      XCTAssertTrue(text.contains("••••cdef"), text)
    }
  }
}
