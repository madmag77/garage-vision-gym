import ComposableArchitecture
import XCTest

/// The test bundle builds, links TCA and runs in the simulator.
final class SmokeTests: XCTestCase {
  func testTheBundleRuns() {
    XCTAssertEqual(LockIsolated(1).value, 1)
  }
}
