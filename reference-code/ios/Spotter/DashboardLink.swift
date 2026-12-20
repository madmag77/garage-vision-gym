import Foundation

/// Reading the setup form: the dashboard link (`http://host:port/#token=…`, the address the kiosk opens) or the
/// address and token typed separately.
enum DashboardLink {
  enum Problem: Error, Equatable {
    /// Not an http(s) URL with a host.
    case malformed
    /// A URL, but no `token=` in its fragment.
    case noToken
  }

  /// The server and token from a dashboard link (a link without a scheme is taken as http, as for `server(from:)`). The token is the fragment's `token` parameter (other fragment
  /// parameters are ignored); the server is the link's scheme, host and port, without path, query or fragment.
  static func parse(_ text: String) -> Result<Credentials, Problem> {
    let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
    let withScheme = trimmed.contains("://") ? trimmed : "http://" + trimmed
    guard let components = URLComponents(string: withScheme), let server = origin(of: components) else {
      return .failure(.malformed)
    }
    var fragment = URLComponents()
    fragment.percentEncodedQuery = components.percentEncodedFragment
    let token = fragment.queryItems?.first(where: { $0.name == "token" })?.value ?? ""
    guard !token.isEmpty else { return .failure(.noToken) }
    return .success(Credentials(server: server, token: token))
  }

  /// The typed server address: "http://host:port", "https://host", or "host:port" (http is assumed). nil if it is
  /// not an address.
  static func server(from text: String) -> URL? {
    let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
    guard !trimmed.isEmpty else { return nil }
    let withScheme = trimmed.contains("://") ? trimmed : "http://" + trimmed
    return URLComponents(string: withScheme).flatMap(origin(of:))
  }

  /// The pair the form would test and save, or nil while either field is unusable.
  static func credentials(server: String, token: String) -> Credentials? {
    let token = token.trimmingCharacters(in: .whitespacesAndNewlines)
    guard let url = self.server(from: server), !token.isEmpty else { return nil }
    return Credentials(server: url, token: token)
  }

  private static func origin(of components: URLComponents) -> URL? {
    guard let scheme = components.scheme?.lowercased(), scheme == "http" || scheme == "https",
          let host = components.host, !host.isEmpty
    else { return nil }
    var origin = URLComponents()
    origin.scheme = scheme
    origin.host = host
    origin.port = components.port
    return origin.url
  }
}
