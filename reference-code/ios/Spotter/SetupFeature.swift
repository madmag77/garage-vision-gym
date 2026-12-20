import ComposableArchitecture
import Foundation

/// Why a connection test or a save failed: the messages under the form.
enum SetupFailure: Equatable, Sendable {
  case notReachable
  case notGymServer
  case wrongToken
  case notSaved
  case notRemoved

  var message: String {
    switch self {
    case .notReachable: "Server not reachable"
    case .notGymServer: "Not a gym server"
    case .wrongToken: "Wrong token"
    case .notSaved: "Couldn't save to the Keychain"
    case .notRemoved: "Couldn't remove the stored token"
    }
  }
}

/// The setup screen's decisions: test the connection, save only after the test passed, disconnect.
///
/// The form's text (the link, the address, the token being typed) is the view's own state, so no token ever sits in
/// the store; the view hands the reducer the pair to test or save.
@Reducer
struct SetupFeature {
  @ObservableState
  struct State: Equatable {
    /// The stored connection when setup was opened from the gear button: shows the token's last 4 characters, Close
    /// and Disconnect.
    var existing: Connection?
    var status: Status = .idle

    init(existing: Connection? = nil, status: Status = .idle) {
      self.existing = existing
      self.status = status
    }
  }

  enum Status: Equatable, Sendable {
    case idle
    case testing
    case passed
    case failed(SetupFailure)
    case saving
  }

  enum Action: Equatable {
    /// The address or token changed: a passed test no longer counts.
    case fieldsChanged
    case testTapped(Credentials)
    case testFinished(SetupFailure?)
    case saveTapped(Credentials)
    case saveFailed
    case disconnectTapped
    case disconnectFailed
    case closeTapped
    case delegate(Delegate)

    enum Delegate: Equatable {
      case saved(Connection)
      case disconnected
      case closed
    }
  }

  @Dependency(\.coreClient) var core
  @Dependency(\.credentialsClient) var credentials

  private enum CancelID { case test }

  var body: some ReducerOf<Self> {
    Reduce { state, action in
      switch action {
      case .fieldsChanged:
        guard state.status != .idle, state.status != .saving else { return .none }
        state.status = .idle
        return .cancel(id: CancelID.test)

      case let .testTapped(credentials):
        guard state.status != .saving else { return .none }
        state.status = .testing
        return .run { [core] send in
          // Only a cancellation escapes `test`, and a cancelled test reports nothing.
          do {
            await send(.testFinished(try await Self.test(credentials, core: core)))
          } catch {}
        }
        .cancellable(id: CancelID.test, cancelInFlight: true)

      case let .testFinished(failure):
        state.status = failure.map(Status.failed) ?? .passed
        return .none

      case let .saveTapped(pair):
        guard state.status == .passed else { return .none }
        state.status = .saving
        return .run { [credentials] send in
          do {
            try credentials.save(pair)
            await send(.delegate(.saved(Connection(pair))))
          } catch {
            await send(.saveFailed)
          }
        }

      case .saveFailed:
        state.status = .failed(.notSaved)
        return .none

      case .disconnectTapped:
        return .merge(
          .cancel(id: CancelID.test),
          .run { [credentials] send in
          // If the Keychain item can't be removed, stay connected and say so: "disconnected" would be a lie.
          do {
            try credentials.clear()
            await send(.delegate(.disconnected))
          } catch {
            await send(.disconnectFailed)
          }
          }
        )

      case .disconnectFailed:
        state.status = .failed(.notRemoved)
        return .none

      case .closeTapped:
        return .send(.delegate(.closed))

      case .delegate:
        return .none
      }
    }
  }

  /// GET /healthz must answer `ok` with a `version`; then GET /sessions/current must accept the token.
  static func test(_ credentials: Credentials, core: CoreClient) async throws -> SetupFailure? {
    do {
      let health = try await core.health(credentials.server)
      guard health.ok, !health.version.isEmpty else { return .notGymServer }
    } catch is CancellationError {
      throw CancellationError()
    } catch CoreError.unreachable {
      return .notReachable
    } catch {
      return .notGymServer
    }
    do {
      _ = try await core.current(credentials)
      return nil
    } catch is CancellationError {
      throw CancellationError()
    } catch CoreError.unauthorized {
      return .wrongToken
    } catch CoreError.unreachable {
      return .notReachable
    } catch {
      return .notGymServer
    }
  }
}
