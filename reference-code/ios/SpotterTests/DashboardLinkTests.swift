import XCTest

final class DashboardLinkTests: XCTestCase {
  private let box = URL(string: "http://gym-box.local:8090")!

  func testAGoodLinkGivesTheServerAndToken() {
    XCTAssertEqual(DashboardLink.parse("http://gym-box.local:8090/#token=s3cr3t-T0ken"),
                   .success(Credentials(server: box, token: "s3cr3t-T0ken")))
  }

  func testSurroundingWhitespaceIsIgnored() {
    XCTAssertEqual(DashboardLink.parse("  http://gym-box.local:8090/#token=abc\n"),
                   .success(Credentials(server: box, token: "abc")))
  }

  func testALinkWithoutATokenIsRefused() {
    XCTAssertEqual(DashboardLink.parse("http://gym-box.local:8090/"), .failure(.noToken))
    XCTAssertEqual(DashboardLink.parse("http://gym-box.local:8090/#token="), .failure(.noToken))
    XCTAssertEqual(DashboardLink.parse("http://gym-box.local:8090/?token=abc"), .failure(.noToken))
  }

  func testAMalformedLinkIsRefused() {
    XCTAssertEqual(DashboardLink.parse("not a link"), .failure(.malformed))
    XCTAssertEqual(DashboardLink.parse(""), .failure(.malformed))
    XCTAssertEqual(DashboardLink.parse("ftp://gym-box.local/#token=abc"), .failure(.malformed))
    XCTAssertEqual(DashboardLink.parse("http:///#token=abc"), .failure(.malformed))
  }

  func testOtherFragmentParametersAndThePathAreIgnored() {
    XCTAssertEqual(DashboardLink.parse("http://192.0.2.10:8090/index.html?x=1#view=wide&token=abc&z=2"),
                   .success(Credentials(server: URL(string: "http://192.0.2.10:8090")!, token: "abc")))
  }

  func testAPercentEncodedTokenIsDecoded() {
    XCTAssertEqual(DashboardLink.parse("http://gym-box.local:8090/#token=a%2Bb%3D"),
                   .success(Credentials(server: box, token: "a+b=")))
  }

  func testTypedServerAddresses() {
    XCTAssertEqual(DashboardLink.server(from: "http://gym-box.local:8090"), box)
    XCTAssertEqual(DashboardLink.server(from: "gym-box.local:8090"), box)
    XCTAssertEqual(DashboardLink.server(from: "http://gym-box.local:8090/some/path"), box)
    XCTAssertEqual(DashboardLink.server(from: "https://gym.example"), URL(string: "https://gym.example")!)
    XCTAssertNil(DashboardLink.server(from: ""))
    XCTAssertNil(DashboardLink.server(from: "http://"))
  }

  func testTheFormNeedsBothFields() {
    XCTAssertEqual(DashboardLink.credentials(server: "gym-box.local:8090", token: " abc "),
                   Credentials(server: box, token: "abc"))
    XCTAssertNil(DashboardLink.credentials(server: "gym-box.local:8090", token: "  "))
    XCTAssertNil(DashboardLink.credentials(server: "", token: "abc"))
  }

  func testALinkWithoutASchemeIsTakenAsHTTP() {
    XCTAssertEqual(DashboardLink.parse("gym-box.local:8090/#token=abc"),
                   .success(Credentials(server: box, token: "abc")))
  }

  func testAnIPv6Link() {
    XCTAssertEqual(DashboardLink.parse("http://[::1]:8090/#token=abc"),
                   .success(Credentials(server: URL(string: "http://[::1]:8090")!, token: "abc")))
  }

  func testALinkWithoutAPort() {
    XCTAssertEqual(DashboardLink.parse("http://gym-box.local/#token=abc"),
                   .success(Credentials(server: URL(string: "http://gym-box.local")!, token: "abc")))
  }

  func testAnHTTPSLink() {
    XCTAssertEqual(DashboardLink.parse("https://gym.example/#token=abc"),
                   .success(Credentials(server: URL(string: "https://gym.example")!, token: "abc")))
  }
}
