import Foundation

@main
struct ReaderTests {
  @MainActor static func main() throws {
    let demo = try Capture.load(URL(fileURLWithPath: CommandLine.arguments[1]))
    precondition(demo.count >= 15 && demo.allSatisfy { $0.timeline?.complete == true })
    let expected = [
      "noservice": 1, "noapp": 2, "unknown": 12, "other": 13, "numeric": 14,
      "mismatch": 15, "expired": 21, "clock": 20, "noip": 23, "nodir": 22, "subnet": 24,
      "invalid": 17, "timeout": 26, "tls": 37, "active": 44,
    ]
    for (id, code) in expected {
      precondition(demo.first { $0.id == id }?.timeline?.diagnosis?.code == code, id)
    }
    let sample = demo.first { $0.id == "tls" }!.packets
    let model = Monitor()
    model.consume(64, sample[0])
    precondition(model.timeline.rows.isEmpty && !model.timeline.fresh)
    model.consume(5, [])
    model.consume(5, [])
    precondition(model.status == 5 && model.timeline.rows.isEmpty)
    for p in sample { model.consume(64, p) }
    precondition(model.status == 64 && model.timeline.diagnosis?.code == 37)
    model.consume(5, [])
    model.consume(5, [])
    precondition(model.status == 5 && model.marker != "实时 USB")
    for i in 0..<64 {
      var b = sample.last!
      b[i] ^= 1
      precondition(Report(b) == nil, "corrupt \(i)")
    }
    for i in 0..<64 { precondition(Report(Array(sample[0].prefix(i))) == nil) }
    var history = Timeline()
    let first = Report(sample[0])!
    for _ in 1...20 { precondition(history.accept(first)) }
    precondition(history.rows.isEmpty && !history.fresh)
    for bytes in sample { precondition(history.accept(Report(bytes)!)) }
    precondition(history.fresh && history.complete)
    let previous = history.rows
    precondition(history.accept(Report(demo.first { $0.id == "noservice" }!.packets[0])!))
    precondition(!history.fresh && history.rows.isEmpty && !previous.isEmpty)
    print(
      "PASS: 15 USB traces, 64 corrupt bytes, 64 truncations, stale frame, reconnect and timeout")
  }
}
