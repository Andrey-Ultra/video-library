import Foundation

/// A failed state refresh does not imply that the local service has exited.
struct ServiceConnection {
  private(set) var notice: String?
  private(set) var needsRestart = false
  private(set) var failures = 0
  private var reportedExit = false

  var retryDelay: Double { Double(max(1, failures) * 2) }

  mutating func succeeded() {
    notice = nil
    needsRestart = false
    failures = 0
    reportedExit = false
  }

  /// Only a confirmed process exit warrants an interrupting alert, once.
  mutating func failed(_ error: Error, serviceIsRunning: Bool) -> String? {
    failures = min(failures + 1, 5)
    needsRestart = !serviceIsRunning
    if needsRestart {
      notice = "Local service stopped. Reopen the app to reconnect."
      guard !reportedExit else { return nil }
      reportedExit = true
      return notice
    }
    let failure = error as NSError
    if failure.domain == NSURLErrorDomain {
      notice = failure.code == URLError.timedOut.rawValue
        ? "The library is taking longer to respond. Retrying…"
        : "Connection interrupted. Reconnecting…"
    } else {
      notice = "Could not refresh the library. Retrying…"
    }
    return nil
  }
}
