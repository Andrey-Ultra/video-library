import Foundation

@main struct ConnectionChecks {
  static func main() {
    var connection = ServiceConnection()
    precondition(connection.notice == nil && connection.retryDelay == 2)
    precondition(connection.failed(URLError(.timedOut), serviceIsRunning: true) == nil,
      "A timeout from a live service must not interrupt indexing with a modal alert")
    precondition(connection.notice?.contains("longer") == true && !connection.needsRestart)
    connection.succeeded()
    precondition(connection.notice == nil && connection.failures == 0)

    for _ in 0..<100 {
      precondition(connection.failed(URLError(.networkConnectionLost), serviceIsRunning: true) == nil)
      precondition(connection.retryDelay <= 10 && !connection.needsRestart)
    }
    precondition(connection.retryDelay == 10)
    connection.succeeded()
    precondition(connection.retryDelay == 2 && connection.notice == nil)

    let responseFailure = NSError(domain: "VideoLibrary", code: 500,
      userInfo: [NSLocalizedDescriptionKey: "Database busy"])
    precondition(connection.failed(responseFailure, serviceIsRunning: true) == nil)
    precondition(connection.notice?.contains("refresh") == true,
      "An HTTP error from a live service is not a process exit")

    let exited = connection.failed(URLError(.cannotConnectToHost), serviceIsRunning: false)
    precondition(exited != nil && connection.needsRestart)
    precondition(connection.failed(URLError(.cannotConnectToHost), serviceIsRunning: false) == nil,
      "A stopped service must not produce an alert on every poll")
    connection.succeeded()
    precondition(!connection.needsRestart && connection.notice == nil)
    precondition(connection.failed(URLError(.cannotConnectToHost), serviceIsRunning: false) != nil,
      "A later independent process exit must still be reported")
    print("PASS: live-service timeouts, retry backoff, recovery, HTTP errors and confirmed exits")
  }
}
