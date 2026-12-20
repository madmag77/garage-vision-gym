import ComposableArchitecture
import XCTest

/// The WS /live loop against a fake socket: auth first, pings, snapshots, backoff, 4401, a dead connection.
final class LiveClientTests: XCTestCase {

  /// A socket the test drives: `deliver` is a frame from core, `serverCloses` ends the connection.
  final class FakeSocket: LiveSocket, @unchecked Sendable {
    private let incoming: AsyncStream<String>
    private let feed: AsyncStream<String>.Continuation
    private var iterator: AsyncStream<String>.Iterator
    let sent: AsyncStream<String>
    private let sentFeed: AsyncStream<String>.Continuation
    let closeCode = LockIsolated(0)
    let closed = LockIsolated(false)

    init() {
      (incoming, feed) = AsyncStream.makeStream(of: String.self)
      iterator = incoming.makeAsyncIterator()
      (sent, sentFeed) = AsyncStream.makeStream(of: String.self)
    }

    func deliver(_ text: String) { feed.yield(text) }

    func serverCloses(code: Int) {
      closeCode.setValue(code)
      feed.finish()
    }

    func send(_ text: String) async throws {
      if closed.value { throw LiveSocketClosed(code: closeCode.value) }
      sentFeed.yield(text)
    }

    func receive() async throws -> String? {
      if let text = await iterator.next() { return text }
      throw LiveSocketClosed(code: closeCode.value)
    }

    func close() {
      closed.setValue(true)
      feed.finish()
    }
  }

  private let credentials = Credentials(server: URL(string: "http://gym-box.local:8090")!, token: "t0k3n")
  private static let stateMessage = #"{"type": "state", "state": \#(LiveStateTests.idleJSON)}"#

  func testTheURLIsLiveOnTheSameHost() {
    XCTAssertEqual(LiveLoop.url(for: URL(string: "http://gym-box.local:8090")!).absoluteString,
                   "ws://gym-box.local:8090/live")
    XCTAssertEqual(LiveLoop.url(for: URL(string: "https://gym.example")!).absoluteString, "wss://gym.example/live")
  }

  func testItAuthenticatesFirstThenYieldsSnapshots() async throws {
    let socket = FakeSocket()
    let urls = LockIsolated<[URL]>([])
    let loop = LiveLoop(connect: { url in urls.withValue { $0.append(url) }; return socket },
                        wait: { _ in try await Task.never() })
    var events = loop.events(credentials).makeAsyncIterator()
    var sent = socket.sent.makeAsyncIterator()

    let first = await sent.next()
    let auth = try XCTUnwrap(first)
    XCTAssertEqual(try JSONSerialization.jsonObject(with: Data(auth.utf8)) as? [String: String],
                   ["type": "auth", "token": "t0k3n"])
    XCTAssertEqual(urls.value, [URL(string: "ws://gym-box.local:8090/live")!])

    socket.deliver(#"{"type": "pong"}"#)
    socket.deliver(Self.stateMessage)
    let event = await events.next()
    XCTAssertEqual(event, .state(try JSONDecoder().decode(LiveState.self, from: Data(LiveStateTests.idleJSON.utf8))))
  }

  func testItPingsEveryFifteenSeconds() async throws {
    let socket = FakeSocket()
    let clock = TestClock()
    let loop = LiveLoop(connect: { _ in socket }, wait: { try await clock.sleep(for: $0.duration) })
    var events = loop.events(credentials).makeAsyncIterator()
    var sent = socket.sent.makeAsyncIterator()
    _ = await sent.next()  // auth
    _ = await sent.next()  // no previews
    socket.deliver(Self.stateMessage)
    _ = await events.next()

    await clock.advance(by: .seconds(14))
    socket.deliver(#"{"type": "pong"}"#)
    await clock.advance(by: .seconds(1))
    let ping = await sent.next()
    XCTAssertEqual(ping, #"{"type":"ping"}"#)
  }

  func testItReconnectsWithBackoff() async {
    let backoffs = LockIsolated<[Duration]>([])
    let loop = LiveLoop(connect: { _ in throw URLError(.cannotConnectToHost) },
                        wait: { wait in if case let .backoff(d) = wait { backoffs.withValue { $0.append(d) } } })
    var disconnects = 0
    for await event in loop.events(credentials) {
      XCTAssertEqual(event, .disconnected)
      disconnects += 1
      if disconnects == 7 { break }
    }
    XCTAssertEqual(Array(backoffs.value.prefix(6)),
                   [.seconds(1), .seconds(2), .seconds(4), .seconds(8), .seconds(15), .seconds(15)])
  }

  func testTheBackoffKeepsGrowingAfterAConnectionThatDidNotLast() async {
    let attempts = LockIsolated(0)
    let backoffs = LockIsolated<[Duration]>([])
    let loop = LiveLoop(
      connect: { _ in
        let attempt = attempts.withValue { $0 += 1; return $0 }
        guard attempt == 2 else { throw URLError(.cannotConnectToHost) }
        let socket = FakeSocket()
        socket.deliver(Self.stateMessage)
        socket.serverCloses(code: 1001)
        return socket
      },
      wait: { wait in
        switch wait {
        case .ping: try await Task.never()
        case let .backoff(d): backoffs.withValue { $0.append(d) }
        }
      })
    var seen: [String] = []
    for await event in loop.events(credentials) {
      if case .state = event { seen.append("state") } else { seen.append("\(event)") }
      if seen.filter({ $0 == "disconnected" }).count == 4 { break }
    }
    XCTAssertEqual(Array(seen.prefix(4)), ["disconnected", "state", "disconnected", "disconnected"])
    XCTAssertEqual(Array(backoffs.value.prefix(3)), [.seconds(1), .seconds(2), .seconds(4)])
  }

  func testAWrongTokenStopsTheLoop() async {
    let attempts = LockIsolated(0)
    let loop = LiveLoop(
      connect: { _ in
        attempts.withValue { $0 += 1 }
        let socket = FakeSocket()
        socket.serverCloses(code: 4401)
        return socket
      },
      wait: { wait in if wait == .ping { try await Task.never() } })
    var events: [LiveEvent] = []
    for await event in loop.events(credentials) { events.append(event) }
    XCTAssertEqual(events, [.unauthorized])
    XCTAssertEqual(attempts.value, 1)
  }

  func testTheBackoffStartsAgainAfterAConnectionThatLastedAPingInterval() async {
    let attempts = LockIsolated(0)
    let pings = LockIsolated(0)
    let backoffs = LockIsolated<[Duration]>([])
    let loop = LiveLoop(
      connect: { _ in
        let attempt = attempts.withValue { $0 += 1; return $0 }
        guard attempt == 2 else { throw URLError(.cannotConnectToHost) }
        let socket = FakeSocket()
        Task {
          var sent = socket.sent.makeAsyncIterator()
          _ = await sent.next()  // auth
          _ = await sent.next()  // no previews
          _ = await sent.next()  // ping
          socket.serverCloses(code: 1001)
        }
        return socket
      },
      wait: { wait in
        switch wait {
        case .ping:
          let first = pings.withValue { $0 += 1; return $0 == 1 }
          if !first { try await Task.never() }
        case let .backoff(d): backoffs.withValue { $0.append(d) }
        }
      })
    var disconnects = 0
    for await _ in loop.events(credentials) {
      disconnects += 1
      if disconnects == 3 { break }
    }
    XCTAssertEqual(Array(backoffs.value.prefix(3)), [.seconds(1), .seconds(1), .seconds(2)])
  }

  func testTheFramesSentAreAuthThenNoPreviewsThenPings() async throws {
    let socket = FakeSocket()
    let clock = TestClock()
    let loop = LiveLoop(connect: { _ in socket }, wait: { try await clock.sleep(for: $0.duration) })
    var events = loop.events(credentials).makeAsyncIterator()
    var sent = socket.sent.makeAsyncIterator()
    socket.deliver(Self.stateMessage)
    _ = await events.next()
    await clock.advance(by: .seconds(15))
    socket.deliver(#"{"type": "pong"}"#)
    await clock.advance(by: .seconds(15))
    var frames: [String] = []
    for _ in 0..<4 { frames.append(await sent.next() ?? "") }
    // The auth's key order is the encoder's choice, so it is compared as an object.
    XCTAssertEqual(try JSONSerialization.jsonObject(with: Data(frames[0].utf8)) as? [String: String],
                   ["type": "auth", "token": "t0k3n"])
    XCTAssertEqual(Array(frames.dropFirst()), [
      #"{"type":"preview","cameras":[]}"#,
      #"{"type":"ping"}"#,
      #"{"type":"ping"}"#,
    ])
  }

  func testStoppingTheConsumerClosesTheSocketAndConnectsNoMore() async throws {
    let socket = FakeSocket()
    let connects = LockIsolated(0)
    let loop = LiveLoop(
      connect: { _ in connects.withValue { $0 += 1 }; return socket },
      wait: { wait in if wait == .ping { try await Task.never() } })
    socket.deliver(Self.stateMessage)
    for await _ in loop.events(credentials) {
      break
    }
    for _ in 0..<200 where !socket.closed.value { try await Task.sleep(for: .milliseconds(10)) }
    XCTAssertTrue(socket.closed.value)
    try await Task.sleep(for: .milliseconds(100))
    XCTAssertEqual(connects.value, 1)
  }

  func testAWrongTokenAfterASnapshotAlsoStopsTheLoop() async {
    let attempts = LockIsolated(0)
    let loop = LiveLoop(
      connect: { _ in
        attempts.withValue { $0 += 1 }
        let socket = FakeSocket()
        socket.deliver(Self.stateMessage)
        socket.serverCloses(code: 4401)
        return socket
      },
      wait: { wait in if wait == .ping { try await Task.never() } })
    var kinds: [String] = []
    for await event in loop.events(credentials) {
      if case .state = event { kinds.append("state") } else { kinds.append("\(event)") }
    }
    XCTAssertEqual(kinds, ["state", "unauthorized"])
    XCTAssertEqual(attempts.value, 1)
  }

  func testAConnectionSilentThroughTwoPingsIsDroppedAndRetried() async throws {
    let socket = FakeSocket()
    let clock = TestClock()
    let loop = LiveLoop(connect: { _ in socket }, wait: { try await clock.sleep(for: $0.duration) })
    var events = loop.events(credentials).makeAsyncIterator()
    var sent = socket.sent.makeAsyncIterator()
    _ = await sent.next()  // auth
    _ = await sent.next()  // no previews
    socket.deliver(Self.stateMessage)
    _ = await events.next()

    await clock.advance(by: .seconds(15))
    _ = await sent.next()  // ping 1, unanswered
    await clock.advance(by: .seconds(15))
    _ = await sent.next()  // ping 2, unanswered
    await clock.advance(by: .seconds(15))
    let event = await events.next()
    XCTAssertEqual(event, .disconnected)
    XCTAssertTrue(socket.closed.value)
  }
}
