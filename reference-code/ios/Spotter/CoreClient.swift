import ComposableArchitecture
import Foundation

/// What can go wrong talking to core, one case per answer the app says something different about (app.py's error
/// mapping: NoSession and Conflict are 409 `{"detail"}`, an outage is 503 `{"detail","db_problem"}`, ValueError and
/// an unknown exercise are 422, the token check is 401).
enum CoreError: Error, Equatable, Sendable {
  /// No answer: the box is off, the address is wrong, or 8 s passed.
  case unreachable
  /// 401: no token, or the wrong one.
  case unauthorized
  /// 409: no workout in progress, or a change that conflicts with it. `detail` is core's sentence.
  case conflict(detail: String)
  /// 503: core can't save to its database right now; nothing was changed.
  case unavailable(detail: String)
  /// Any other refusal. `detail` is core's `detail` when it is a string (a validation 422 sends a list: nil).
  case rejected(status: Int, detail: String?)
  /// A success whose body isn't what this endpoint answers.
  case malformed
}

/// `source` of POST /sessions/current/weight. Core accepts "dashboard", "voice" and "watch" only (api.py `WeightIn`,
/// and the `sets_weight_source` check constraint), so the app's ± buttons send `dashboard`: core has no "app". The
/// Watch's Crown sends `watch`.
enum WeightSource: String, Encodable, Sendable {
  case voice
  case dashboard
  case watch
}

/// `reason` of POST /sessions/current/end: Siri says "voice", the app's button "app", the Watch "watch".
enum EndReason: String, Encodable, Sendable {
  case voice
  case app
  case watch
}

/// The REST plumbing: URL, bearer header, JSON body, 8-second timeout, status → `CoreError`.
struct CoreHTTP: Sendable {
  static let timeout: TimeInterval = 8

  let session: URLSession
  /// Each request's `timeoutInterval`. The app's own default is `timeout`; Siri commands use a shorter one.
  var requestTimeout: TimeInterval = CoreHTTP.timeout

  /// An ephemeral session whose requests give up after `timeout` (8 s by default; a Siri command passes less).
  /// Tests pass a stub `URLProtocol`.
  /// `via` goes out as every request's `X-Spotter-Via` header, which core logs: "siri" for the Siri commands, so a
  /// wrong exercise in core's log can be told from a tap in the app.
  static func makeSession(timeout: TimeInterval = CoreHTTP.timeout, protocolClasses: [AnyClass]? = nil,
                          via: String? = nil) -> URLSession {
    let configuration = URLSessionConfiguration.ephemeral
    if let via {
      configuration.httpAdditionalHeaders = ["X-Spotter-Via": via]
    }
    configuration.timeoutIntervalForRequest = timeout
    configuration.timeoutIntervalForResource = timeout
    configuration.waitsForConnectivity = false
    configuration.urlCache = nil
    configuration.requestCachePolicy = .reloadIgnoringLocalCacheData
    configuration.httpShouldSetCookies = false
    if let protocolClasses {
      configuration.protocolClasses = protocolClasses
    }
    return URLSession(configuration: configuration)
  }

  func request(_ method: String, _ server: URL, _ path: String, query: [URLQueryItem] = [], token: String?,
               body: (any Encodable)? = nil) throws -> URLRequest {
    guard var components = URLComponents(url: server, resolvingAgainstBaseURL: false) else {
      throw CoreError.malformed
    }
    components.path = path
    components.queryItems = query.isEmpty ? nil : query
    components.fragment = nil
    guard let url = components.url else { throw CoreError.malformed }
    var request = URLRequest(url: url, timeoutInterval: requestTimeout)
    request.httpMethod = method
    request.setValue("application/json", forHTTPHeaderField: "Accept")
    if let token {
      request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
    }
    if let body {
      request.setValue("application/json", forHTTPHeaderField: "Content-Type")
      do {
        request.httpBody = try JSONEncoder().encode(body)
      } catch {
        // e.g. a NaN weight: nothing was sent.
        throw CoreError.malformed
      }
    }
    return request
  }

  /// Sends the request; returns the body and status of a 2xx answer, throws `CoreError` for anything else.
  func send(_ request: URLRequest) async throws -> (Data, Int) {
    let data: Data
    let response: URLResponse
    do {
      (data, response) = try await session.data(for: request)
    } catch is CancellationError {
      throw CancellationError()
    } catch let error as URLError where error.code == .cancelled {
      throw CancellationError()
    } catch {
      throw CoreError.unreachable
    }
    guard let status = (response as? HTTPURLResponse)?.statusCode else { throw CoreError.malformed }
    if let error = Self.error(status: status, body: data) { throw error }
    return (data, status)
  }

  func decode<T: Decodable>(_ type: T.Type, from data: Data) throws -> T {
    do {
      return try JSONDecoder().decode(type, from: data)
    } catch {
      throw CoreError.malformed
    }
  }

  func call<T: Decodable>(_ type: T.Type, _ method: String, _ server: URL, _ path: String,
                          query: [URLQueryItem] = [], token: String?, body: (any Encodable)? = nil) async throws -> T {
    let (data, _) = try await send(request(method, server, path, query: query, token: token, body: body))
    return try decode(type, from: data)
  }

  /// nil for a 2xx; otherwise the error the status and core's `{"detail": ...}` body stand for.
  static func error(status: Int, body: Data) -> CoreError? {
    if (200..<300).contains(status) { return nil }
    let object = try? JSONSerialization.jsonObject(with: body) as? [String: Any]
    let detail = object?["detail"] as? String
    switch status {
    case 401: return .unauthorized
    case 409: return .conflict(detail: detail ?? "")
    case 503: return .unavailable(detail: detail ?? "")
    default: return .rejected(status: status, detail: detail)
    }
  }
}

private struct ExerciseBody: Encodable {
  var slug: String
}

private struct WeightBody: Encodable {
  var kg: Double
  var source: WeightSource
}

private struct EndBody: Encodable {
  var reason: EndReason
}

private struct HeartRateBody: Encodable {
  var bpm: Int
  /// The reading's time, Unix seconds.
  var t: Double
}

/// One reading of a workout's heart-rate series: beats per minute at `t`, Unix seconds.
struct HeartRateSample: Encodable, Equatable, Sendable {
  var bpm: Int
  var t: Double
}

private struct HeartRatesBody: Encodable {
  var readings: [HeartRateSample]
}

/// PATCH /sets/{id}: only the fields given change. `clearsWeight` sends `"weight_kg": null` (no weight).
struct SetChange: Encodable, Equatable, Sendable {
  var reps: Int? = nil
  var repsBySide: Sides? = nil
  var distanceM: Double? = nil
  var durationS: Double? = nil
  var weightKg: Double? = nil
  var clearsWeight = false

  enum CodingKeys: String, CodingKey {
    case reps
    case repsBySide = "reps_by_side"
    case distanceM = "distance_m"
    case durationS = "duration_s"
    case weightKg = "weight_kg"
  }

  func encode(to encoder: Encoder) throws {
    var c = encoder.container(keyedBy: CodingKeys.self)
    try c.encodeIfPresent(reps, forKey: .reps)
    try c.encodeIfPresent(repsBySide, forKey: .repsBySide)
    try c.encodeIfPresent(distanceM, forKey: .distanceM)
    try c.encodeIfPresent(durationS, forKey: .durationS)
    if clearsWeight {
      try c.encodeNil(forKey: .weightKg)
    } else {
      try c.encodeIfPresent(weightKg, forKey: .weightKg)
    }
  }
}

/// POST /sessions/{id}/sets: a set added afterwards, with its exercise's measure's number only.
struct NewSet: Encodable, Equatable, Sendable {
  var exercise: String
  var weightKg: Double? = nil
  var reps: Int? = nil
  var repsBySide: Sides? = nil
  var distanceM: Double? = nil
  var durationS: Double? = nil

  enum CodingKeys: String, CodingKey {
    case exercise
    case weightKg = "weight_kg"
    case reps
    case repsBySide = "reps_by_side"
    case distanceM = "distance_m"
    case durationS = "duration_s"
  }
}

private struct RelabelBody: Encodable {
  var exercise: String
}

/// A workout a health platform saved for a session, as core stores it: `provider` is a slug naming the platform and
/// `id` is that platform's own id for the workout, kept as an opaque string. Whoever saves the workout builds the
/// value; this shared code only carries it to core and never interprets either field.
struct HealthWorkoutRef: Codable, Hashable, Sendable {
  var provider: String
  var id: String
  /// When it ran, kept in the Watch's outbox to read its heart rate by; never sent.
  var during: DateInterval? = nil
}

private struct HealthWorkoutBody: Encodable {
  var provider: String
  var id: String
}

private struct EndedBody: Decodable {
  var endedSession: EndedSession

  enum CodingKeys: String, CodingKey {
    case endedSession = "ended_session"
  }
}

/// Core's REST API (api.py), one closure per route the app uses. Every call but `health` sends the bearer token.
@DependencyClient
struct CoreClient: Sendable {
  /// GET /healthz (no token).
  var health: @Sendable (_ server: URL) async throws -> Health
  /// GET /sessions/current.
  var current: @Sendable (_ credentials: Credentials) async throws -> LiveState
  /// POST /sessions.
  var start: @Sendable (_ credentials: Credentials) async throws -> StartResult
  /// POST /sessions/current/exercise {slug}.
  var selectExercise: @Sendable (_ credentials: Credentials, _ exercise: Exercise) async throws -> LiveState
  /// POST /sessions/current/weight {kg, source}.
  var setWeight: @Sendable (_ credentials: Credentials, _ kg: Double, _ source: WeightSource) async throws -> LiveState
  /// POST /sessions/current/set/end.
  var endSet: @Sendable (_ credentials: Credentials) async throws -> LiveState
  /// POST /sessions/current/end {reason}.
  var endSession: @Sendable (_ credentials: Credentials, _ reason: EndReason) async throws -> EndResult
  /// GET /sessions?limit=N, newest first.
  var sessions: @Sendable (_ credentials: Credentials, _ limit: Int) async throws -> [SessionSummary]
  /// GET /sessions/{id}.
  var session: @Sendable (_ credentials: Credentials, _ id: String) async throws -> SessionDetail
  /// PUT /sessions/{id}/health-workout {provider, id}: the health workout the Watch saved for a session.
  var linkHealthWorkout: @Sendable (_ credentials: Credentials, _ sessionId: String, _ workout: HealthWorkoutRef)
    async throws -> Void
  /// POST /sessions/current/set/start: a manual exercise's set and its clip start now (409 for a counted exercise,
  /// none chosen, or a set open).
  var startSet: @Sendable (_ credentials: Credentials) async throws -> LiveState
  /// PATCH /sets/{id}: the edited session's detail.
  var patchSet: @Sendable (_ credentials: Credentials, _ setId: String, _ change: SetChange) async throws
    -> SessionDetail
  /// DELETE /sets/{id}: the set with its reps and clips; the session's detail.
  var deleteSet: @Sendable (_ credentials: Credentials, _ setId: String) async throws -> SessionDetail
  /// POST /sessions/{id}/sets: the session's detail.
  var addSet: @Sendable (_ credentials: Credentials, _ sessionId: String, _ set: NewSet) async throws -> SessionDetail
  /// PATCH /exercise_blocks/{id} {exercise}: the session's detail.
  var relabelBlock: @Sendable (_ credentials: Credentials, _ blockId: String, _ exercise: Exercise) async throws
    -> SessionDetail
  /// POST /sessions/current/heart-rate {bpm, t}: the Watch's newest heart-rate reading. Core answers 204, 409 with
  /// no workout in progress.
  var sendHeartRate: @Sendable (_ credentials: Credentials, _ bpm: Int, _ at: Date) async throws -> Void
  /// PUT /sessions/{id}/heart-rate {readings}: the saved workout's whole series; core works the sets' numbers out again.
  var sendHeartRates: @Sendable (_ credentials: Credentials, _ sessionId: String, _ readings: [HeartRateSample])
    async throws -> Void
  /// GET /progress/days: every workout with a finished set, newest first.
  var trainingDays: @Sendable (_ credentials: Credentials) async throws -> [TrainingDay]
  /// GET /progress/muscles: every workout's sets by exercise, and the exercises' muscles.
  var muscleSets: @Sendable (_ credentials: Credentials) async throws -> MuscleSets
  /// GET /progress/exercises: the exercises with finished sets, the latest trained first.
  var progressExercises: @Sendable (_ credentials: Credentials) async throws -> [ProgressExercise]
  /// GET /progress/exercises/{slug}: one exercise's numbers by workout and its records.
  var exerciseProgress: @Sendable (_ credentials: Credentials, _ slug: String) async throws -> ExerciseProgress
}

extension CoreClient {
  /// A client whose requests give up after `timeout` (the request's interval and the session's resource limit), and
  /// carry `via` as `X-Spotter-Via` (makeSession).
  static func live(timeout: TimeInterval, via: String? = nil) -> CoreClient {
    live(session: CoreHTTP.makeSession(timeout: timeout, via: via), timeout: timeout)
  }

  static func live(session: URLSession, timeout: TimeInterval = CoreHTTP.timeout) -> CoreClient {
    let http = CoreHTTP(session: session, requestTimeout: timeout)
    return CoreClient(
      health: { server in
        try await http.call(Health.self, "GET", server, "/healthz", token: nil)
      },
      current: { c in
        try await http.call(LiveState.self, "GET", c.server, "/sessions/current", token: c.token)
      },
      start: { c in
        let (data, status) = try await http.send(http.request("POST", c.server, "/sessions", token: c.token))
        return StartResult(state: try http.decode(LiveState.self, from: data), created: status == 201)
      },
      selectExercise: { c, exercise in
        try await http.call(LiveState.self, "POST", c.server, "/sessions/current/exercise", token: c.token,
                            body: ExerciseBody(slug: exercise.rawValue))
      },
      setWeight: { c, kg, source in
        try await http.call(LiveState.self, "POST", c.server, "/sessions/current/weight", token: c.token,
                            body: WeightBody(kg: kg, source: source))
      },
      endSet: { c in
        try await http.call(LiveState.self, "POST", c.server, "/sessions/current/set/end", token: c.token)
      },
      endSession: { c, reason in
        let (data, _) = try await http.send(http.request("POST", c.server, "/sessions/current/end", token: c.token,
                                                         body: EndBody(reason: reason)))
        return EndResult(state: try http.decode(LiveState.self, from: data),
                         ended: try http.decode(EndedBody.self, from: data).endedSession)
      },
      sessions: { c, limit in
        try await http.call([SessionSummary].self, "GET", c.server, "/sessions",
                            query: [URLQueryItem(name: "limit", value: String(limit))], token: c.token)
      },
      session: { c, id in
        try await http.call(SessionDetail.self, "GET", c.server, "/sessions/\(id)", token: c.token)
      },
      linkHealthWorkout: { c, id, workout in
        _ = try await http.send(http.request("PUT", c.server, "/sessions/\(id)/health-workout", token: c.token,
                                             body: HealthWorkoutBody(provider: workout.provider, id: workout.id)))
      },
      startSet: { c in
        try await http.call(LiveState.self, "POST", c.server, "/sessions/current/set/start", token: c.token)
      },
      patchSet: { c, id, change in
        try await http.call(SessionDetail.self, "PATCH", c.server, "/sets/\(id)", token: c.token, body: change)
      },
      deleteSet: { c, id in
        try await http.call(SessionDetail.self, "DELETE", c.server, "/sets/\(id)", token: c.token)
      },
      addSet: { c, session, set in
        try await http.call(SessionDetail.self, "POST", c.server, "/sessions/\(session)/sets", token: c.token,
                            body: set)
      },
      relabelBlock: { c, id, exercise in
        try await http.call(SessionDetail.self, "PATCH", c.server, "/exercise_blocks/\(id)", token: c.token,
                            body: RelabelBody(exercise: exercise.rawValue))
      },
      sendHeartRate: { c, bpm, at in
        _ = try await http.send(http.request("POST", c.server, "/sessions/current/heart-rate", token: c.token,
                                             body: HeartRateBody(bpm: bpm, t: at.timeIntervalSince1970)))
      },
      sendHeartRates: { c, session, readings in
        _ = try await http.send(http.request("PUT", c.server, "/sessions/\(session)/heart-rate", token: c.token,
                                             body: HeartRatesBody(readings: readings)))
      },
      trainingDays: { c in
        try await http.call([TrainingDay].self, "GET", c.server, "/progress/days", token: c.token)
      },
      muscleSets: { c in
        try await http.call(MuscleSets.self, "GET", c.server, "/progress/muscles", token: c.token)
      },
      progressExercises: { c in
        try await http.call([ProgressExercise].self, "GET", c.server, "/progress/exercises", token: c.token)
      },
      exerciseProgress: { c, slug in
        try await http.call(ExerciseProgress.self, "GET", c.server, "/progress/exercises/\(slug)", token: c.token)
      })
  }
}

extension CoreClient: DependencyKey {
  static let liveValue = CoreClient.live(session: CoreHTTP.makeSession())
  static let testValue = CoreClient()
}

extension DependencyValues {
  var coreClient: CoreClient {
    get { self[CoreClient.self] }
    set { self[CoreClient.self] = newValue }
  }
}
