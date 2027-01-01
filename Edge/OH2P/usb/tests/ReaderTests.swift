import Foundation

@main
struct ReaderTests {
  @MainActor static func main() throws {
    guard Set(Entry.names.keys) == Set(1...93) else {
      print("FAIL: RC4 step labels missing")
      exit(1)
    }
    for n in [9, 19, 49, 50, 51, 52, 53, 54, 55, 56, 57, 58, 59, 60, 63] {
      precondition(Entry(id: 0, time: 0, code: n).fault)
    }
    let demo = try Capture.load(URL(fileURLWithPath: CommandLine.arguments[1]))
    precondition(demo.count >= 15 && demo.allSatisfy { $0.timeline?.complete == true })
    let expected = [
      "noservice": 1, "noapp": 2, "unknown": 12, "other": 13, "numeric": 14,
      "mismatch": 15, "expired": 21, "clock": 20, "noip": 23, "nodir": 22, "subnet": 24,
      "invalid": 17, "timeout": 26, "tls": 37, "active": 44,
    ]
    let rc3 = [
      "rc3-other-mounted": 56,
      "rc3-active": 44,
      "rc3-numeric": 53,
      "rc3-bad-layer": 51,
      "rc3-unknown": 9,
      "rc3-unknown-ubi": 19,
      "rc3-malformed": 49,
      "rc3-missing-proc": 11,
      "rc3-duplicate": 13,
      "rc3-missing-table": 54,
      "rc3-duplicate-name": 55,
      "rc3-short": 57,
      "rc3-missing-sys": 58,
      "rc3-tls": 37,
      "rc3-timeout": 26,
    ]
    let rc4 = [
      "rc4-rom-memory": 72,
      "rc4-active": 44,
      "rc4-subtree": 70,
      "rc4-rom-ro-memory": 72,
      "rc4-bad-pivot": 81,
      "rc4-other-mounted": 56,
      "rc4-numeric": 53,
      "rc4-short": 57,
      "rc4-missing-table": 54,
      "rc4-missing-sys": 58,
      "rc4-tls": 37,
      "rc4-timeout": 26,
    ]
    precondition(demo.count == expected.count + rc3.count + rc4.count)
    for (id, code) in rc4 {
      guard let scene = demo.first(where: { $0.id == id }), let t = scene.timeline, t.complete,
        t.diagnosis?.code == code
      else {
        print("FAIL: wrong reason", id)
        exit(1)
      }
      precondition(t.mountDetails.count == 5)
      let model = Monitor()
      for packet in scene.packets { model.consume(64, packet) }
      precondition(
        model.timeline.complete && model.status == 64 && model.heading == Entry.names[code])
      if id == "rc4-active" {
        precondition(
          t.rows.map { $0.code } == [
            1, 2, 3, 4, 8, 64, 67, 69, 66, 93, 90, 91, 92, 88, 61, 10, 16, 18, 48, 25, 31, 32, 36,
            38, 40, 42, 44,
          ])
        precondition(!t.mountDetails.contains { $0.warning })
      }
      if id == "rc4-rom-memory" {
        precondition(t.mountDetails.map { $0.warning } == [false, false, true, true, true])
        precondition(t.rows.suffix(2).map { $0.code } == [52, 12])
      }
      if id == "rc4-rom-ro-memory" {
        precondition(t.mountDetails.map { $0.warning } == [false, false, true, false, false])
      }
      if id == "rc4-subtree" {
        precondition(t.mountDetails.map { $0.warning } == [false, true, false, false, false])
      }
    }
    for (id, code) in expected.merging(rc3, uniquingKeysWith: { a, _ in a }) {
      precondition(demo.first { $0.id == id }?.timeline?.diagnosis?.code == code, id)
    }
    let finished = demo.first { $0.id == "rc3-active" }!
    let frames = finished.packets.compactMap { Report($0) }
    let tails = frames.filter { $0.entries.first?.id == 16 && $0.total == 18 }
    let head = frames.first { $0.entries.first?.id == 0 && $0.total == 18 }!
    precondition(frames.count == finished.packets.count && tails.count >= 2)
    var partial = Timeline()
    for page in tails { precondition(partial.accept(page)) }
    precondition(
      partial.fresh && !partial.complete && partial.diagnosis == nil && partial.mountDetails.isEmpty
    )
    // A disconnected viewer may receive page two before page one.
    var complete = Timeline()
    let pages = [tails.first!, head, tails.last!].sorted { $0.second < $1.second }
    for page in pages { precondition(complete.accept(page)) }
    precondition(complete.fresh && complete.complete && complete.rows.count == 18)
    precondition(complete.diagnosis?.code == 44)
    let stopped = demo.first { $0.id == "rc3-numeric" }!
    let m = Monitor()
    for bytes in stopped.packets { m.consume(64, bytes) }
    precondition(m.status == 64 && m.timeline.rows.suffix(3).map { $0.code } == [53, 14, 12])
    precondition(m.heading == Entry.names[53] && m.timeline.diagnosis?.fault == true)
    precondition(m.timeline.mountDetails.isEmpty)
    for c in [70, 71, 72, 73, 74, 75, 76, 77, 78, 79, 80, 81, 82, 83, 84, 85, 86, 87, 89] {
      precondition(Entry(id: 0, time: 0, code: c).fault)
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
      "PASS: \(demo.count) USB traces, multi-page ordering, 64 corrupt bytes, 64 truncations, stale frame, reconnect and timeout"
    )
  }
}
