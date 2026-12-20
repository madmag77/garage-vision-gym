import ConcurrencyExtras
import XCTest

/// The credentials message the iPhone sends the Watch (WatchConnectivity's application context), and the Keychain
/// wrapper that sends it.
final class PhoneLinkTests: XCTestCase {
  private let pair = Credentials(server: URL(string: "http://gym-box.local:8090")!, token: "0123456789abcdef")

  func testCredentialsGoAcrossAndComeBack() {
    XCTAssertEqual(PhoneLink.update(from: PhoneLink.context(for: pair)), .set(pair))
  }

  func testNoCredentialsTellTheWatchToForget() {
    XCTAssertEqual(PhoneLink.update(from: PhoneLink.context(for: nil)), .forget)
  }

  func testAContextThatWasNeverSentOrIsGarbageChangesNothing() {
    XCTAssertNil(PhoneLink.update(from: [:]))
    XCTAssertNil(PhoneLink.update(from: ["credentials": "not data"]))
    XCTAssertNil(PhoneLink.update(from: ["credentials": Data("{}".utf8)]))
  }

  func testSavingAndClearingAlsoTellTheWatch() throws {
    let sent = LockIsolated<[Credentials?]>([])
    let client = CredentialsClient.handingOffToWatch(
      CredentialsClient(load: { nil }, save: { _ in }, clear: {}), link: { c in sent.withValue { $0.append(c) } })
    try client.save(pair)
    try client.clear()
    XCTAssertEqual(sent.value, [pair, nil])
  }

  func testAFailedSaveTellsTheWatchNothing() {
    struct Failed: Error {}
    let sent = LockIsolated<[Credentials?]>([])
    let client = CredentialsClient.handingOffToWatch(
      CredentialsClient(load: { nil }, save: { _ in throw Failed() }, clear: { throw Failed() }),
      link: { c in sent.withValue { $0.append(c) } })
    XCTAssertThrowsError(try client.save(pair))
    XCTAssertThrowsError(try client.clear())
    XCTAssertEqual(sent.value, [])
  }
}
