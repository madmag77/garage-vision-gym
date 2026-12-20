import ComposableArchitecture
import Foundation
import os

/// What the live connection reports to the app.
enum LiveEvent: Equatable, Sendable {
  /// A `{"type":"state"}` snapshot.
  case state(LiveState)
  /// The connection failed or dropped; the loop tries again after its backoff.
  case disconnected
  /// Core closed the socket with 4401 (wrong token). The loop stops.
  case unauthorized
}

/// One WebSocket connection, as the loop needs it. `URLSessionLiveSocket` is the real one; tests use a fake.
protocol LiveSocket: Sendable {
  func send(_ text: String) async throws
  /// The next text frame, or nil for a binary frame. Throws `LiveSocketClosed` once the connection has ended.
  func receive() async throws -> String?
  /// Ends the connection; a pending `receive` throws.
  func close()
}

struct LiveSocketClosed: Error, Equatable {
  /// The WebSocket close code (core sends 4401 for a wrong token), or 0 when there was none.
  var code: Int
}

/// WS /live (core/src/gymcore/ws.py): `{"type":"auth","token"}` first, a `{"type":"ping"}` every 15 s, each
/// `{"type":"state"}` snapshot yielded, reconnecting after 1, 2, 4, 8 and then every 15 s. A connection that has
/// answered nothing (core answers each ping with a pong) through two pings is dead: it is closed and reconnected.
/// It asks for no previews right after the auth (`{"type":"preview","cameras":[]}`): core's default is the side
/// camera, about 10 JPEGs a second that the app would never show. The backoff starts again only after a connection
/// that lasted a ping interval, so a core that crashes at once is not retried every second.
struct LiveLoop: Sendable {
  static let backoff: [Duration] = [.seconds(1), .seconds(2), .seconds(4), .seconds(8), .seconds(15)]
  static let pingEvery: Duration = .seconds(15)
  static let silentPingsAllowed = 2
  static let unauthorizedCode = 4401
  static let pingMessage = #"{"type":"ping"}"#
  static let noPreviewsMessage = #"{"type":"preview","cameras":[]}"#
  static let log = Logger(subsystem: "spotter", category: "live")

  /// A pause the loop takes: before the next ping, or before reconnecting.
  enum Wait: Equatable, Sendable {
    case ping
    case backoff(Duration)

    var duration: Duration {
      switch self {
      case .ping: LiveLoop.pingEvery
      case let .backoff(duration): duration
      }
    }
  }

  var connect: @Sendable (URL) async throws -> any LiveSocket
  var wait: @Sendable (Wait) async throws -> Void

  /// ws://host:port/live for http://host:port (wss for https).
  static func url(for server: URL) -> URL {
    var components = URLComponents(url: server, resolvingAgainstBaseURL: false)!
    components.scheme = components.scheme == "https" ? "wss" : "ws"
    components.path = "/live"
    components.query = nil
    components.fragment = nil
    return components.url!
  }

  static func authMessage(token: String) -> String {
    let data = try! JSONEncoder().encode(["type": "auth", "token": token])
    return String(decoding: data, as: UTF8.self)
  }

  /// The snapshot in a `{"type":"state","state":{...}}` message; nil for anything else (a pong).
  static func decodeState(_ text: String) -> LiveState? {
    struct Envelope: Decodable {
      var type: String
      var state: LiveState?
    }
    guard let envelope = try? JSONDecoder().decode(Envelope.self, from: Data(text.utf8)), envelope.type == "state"
    else { return nil }
    return envelope.state
  }

  func events(_ credentials: Credentials) -> AsyncStream<LiveEvent> {
    AsyncStream { continuation in
      let task = Task {
        await run(credentials) { continuation.yield($0) }
        continuation.finish()
      }
      continuation.onTermination = { _ in task.cancel() }
    }
  }

  /// Connects, and reconnects, until cancelled or refused with 4401.
  func run(_ credentials: Credentials, emit: @escaping @Sendable (LiveEvent) -> Void) async {
    var failures = 0
    while !Task.isCancelled {
      var end = SessionEnd()
      var socket: (any LiveSocket)?
      do {
        let connected = try await connect(Self.url(for: credentials.server))
        socket = connected
        end = try await withTaskCancellationHandler {
          try await connected.send(Self.authMessage(token: credentials.token))
          try await connected.send(Self.noPreviewsMessage)
          return await session(connected, emit: emit)
        } onCancel: {
          connected.close()
        }
      } catch {
        if !Task.isCancelled { Self.log.error("connecting failed: \(error.localizedDescription, privacy: .public)") }
      }
      socket?.close()
      if Task.isCancelled { return }
      if end.unauthorized {
        emit(.unauthorized)
        return
      }
      emit(.disconnected)
      if end.lasted { failures = 0 }
      let delay = Self.backoff[min(failures, Self.backoff.count - 1)]
      failures += 1
      do { try await wait(.backoff(delay)) } catch { return }
    }
  }

  struct SessionEnd: Equatable, Sendable {
    /// The connection lasted at least one ping interval: the next retry starts the backoff again.
    var lasted = false
    var unauthorized = false
  }

  /// One connection: receives until it ends, pinging every 15 s.
  func session(_ socket: any LiveSocket, emit: @escaping @Sendable (LiveEvent) -> Void) async -> SessionEnd {
    let silentPings = LockIsolated(0)
    let lasted = LockIsolated(false)
    let unauthorized = await withTaskGroup(of: Bool?.self) { group in
      group.addTask {
        do {
          while true {
            guard let text = try await socket.receive() else { continue }
            silentPings.setValue(0)
            if let state = Self.decodeState(text) {
              emit(.state(state))
            } else if text.contains(#""state""#) {
              Self.log.error("a state frame did not decode (\(text.utf8.count) bytes)")
            }
          }
        } catch let closed as LiveSocketClosed {
          return closed.code == Self.unauthorizedCode
        } catch {
          return false
        }
      }
      group.addTask {
        do {
          while true {
            try await wait(.ping)
            lasted.setValue(true)
            let dead = silentPings.withValue { count in
              if count >= Self.silentPingsAllowed { return true }
              count += 1
              return false
            }
            if dead {
              socket.close()
              return false
            }
            try await socket.send(Self.pingMessage)
          }
        } catch is CancellationError {
          return nil
        } catch {
          socket.close()
          return false
        }
      }
      var result = false
      for await outcome in group {
        guard let outcome else { continue }
        result = outcome
        socket.close()
        group.cancelAll()
        break
      }
      return result
    }
    return SessionEnd(lasted: lasted.value, unauthorized: unauthorized)
  }
}

/// The real socket: URLSessionWebSocketTask. The 8 s request timeout (as `CoreHTTP.timeout`) bounds only the
/// handshake with a box that is off; an idle open socket is not closed by it. The loop's pings catch a dead one.
final class URLSessionLiveSocket: LiveSocket, @unchecked Sendable {
  private static let session: URLSession = {
    let configuration = URLSessionConfiguration.default
    configuration.timeoutIntervalForRequest = CoreHTTP.timeout
    return URLSession(configuration: configuration)
  }()

  private let task: URLSessionWebSocketTask

  init(url: URL) {
    task = Self.session.webSocketTask(with: url)
    task.resume()
  }

  func send(_ text: String) async throws {
    try await task.send(.string(text))
  }

  func receive() async throws -> String? {
    do {
      switch try await task.receive() {
      case let .string(text): return text
      case .data: return nil
      @unknown default: return nil
      }
    } catch {
      throw LiveSocketClosed(code: task.closeCode.rawValue)
    }
  }

  func close() {
    task.cancel(with: .normalClosure, reason: nil)
  }
}

extension LiveLoop {
  static let live = LiveLoop(
    connect: { URLSessionLiveSocket(url: $0) },
    wait: { try await Task.sleep(for: $0.duration) })
}

@DependencyClient
struct LiveClient: Sendable {
  var events: @Sendable (_ credentials: Credentials) -> AsyncStream<LiveEvent> = { _ in AsyncStream { $0.finish() } }
}

extension LiveClient: DependencyKey {
  static let liveValue = LiveClient(events: { LiveLoop.live.events($0) })
  static let testValue = LiveClient()
}

extension DependencyValues {
  var liveClient: LiveClient {
    get { self[LiveClient.self] }
    set { self[LiveClient.self] = newValue }
  }
}
