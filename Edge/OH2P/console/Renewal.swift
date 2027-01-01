import SwiftUI

#if RENEWABLE
  let renewable = true
#else
  let renewable = false
#endif

struct BoardReport: Codable {
  var known: Bool
  var elapsed: Int
  var readMs: Int
  var sourceMic: Int, sourceMark: Int, sourceLED: Int
  var currentMute: Bool
  var deviceHold: Int
  var muteEdges: Int, releaseEdges: Int, wakeEdges: Int
  var muteAt: Int, releaseAt: Int, wakeAt: Int
  var sensorAge: Int
  var deviceLocked: Bool
  var sourceSequence: Int

  var coherent: Bool {
    guard (0...301000).contains(elapsed), (0...5000).contains(deviceHold),
      (0...1200).contains(sourceSequence), [0, 1, 255].contains(sourceMic),
      [0, 1, 255].contains(sourceMark), (0...999).contains(sourceLED) || sourceLED == 65535,
      (0...65535).contains(readMs), (0...65535).contains(sensorAge),
      [muteAt, releaseAt, wakeAt].allSatisfy({ (0...elapsed).contains($0) }),
      [muteEdges, releaseEdges, wakeEdges].allSatisfy({ (0...Int(UInt32.max)).contains($0) })
    else { return false }
    if known
      && (readMs > 450 || sensorAge > 625 || sourceMic == 255 || sourceMark == 255
        || sourceLED == 65535 || sourceSequence == 0)
    {
      return false
    }
    if currentMute
      && !(known && deviceLocked && sourceMic == 1 && sourceMark == 1 && sourceLED == 7)
    {
      return false
    }
    return deviceLocked
      || (!currentMute && sourceMic != 1 && sourceMark != 1 && sourceLED != 7 && releaseEdges > 0
        && deviceHold == 5000)
  }

  func matches(_ s: Snapshot) -> Bool {
    guard coherent, currentMute == (s.mute == "reported"), !deviceLocked || s.locked else {
      return false
    }
    if s.ready || s.mode != 0 {
      return known && sourceMic == 0 && sourceMark == 0 && sourceLED == 0 && !deviceLocked
        && s.released && s.verified && !s.locked
    }
    return true
  }
}

struct SignalsLine: View {
  let value: BoardReport?

  func bit(_ n: Int, off: String, on: String) -> String {
    n == 0 ? off : (n == 1 ? on : "未知")
  }
  func count(_ n: Int, at: Int) -> String {
    guard n > 0 else { return "0" }
    return "\(n) 次 · " + String(format: "%.3f s", Double(at) / 1000)
  }
  var body: some View {
    VStack(alignment: .leading, spacing: 6) {
      if let v = value {
        HStack(spacing: 16) {
          Text("麦克风  " + bit(v.sourceMic, off: "未禁麦", on: "禁用"))
          Text("禁麦标记  " + bit(v.sourceMark, off: "无", on: "有"))
          Text("灯号  " + (v.sourceLED == 65535 ? "未知" : String(v.sourceLED)))
          Spacer()
          Text(v.known ? "采样 \(v.sourceSequence)  ·  \(v.sensorAge) ms 前" : "读数待核实")
            .foregroundStyle(v.known ? Color.secondary : Color.orange)
        }
        HStack(spacing: 15) {
          Text("连接后")
          Text("禁麦 " + count(v.muteEdges, at: v.muteAt))
          Text("解除 " + count(v.releaseEdges, at: v.releaseAt))
          Text("小爱 " + count(v.wakeEdges, at: v.wakeAt))
          Spacer()
        }.foregroundStyle(.secondary)
      } else {
        Label("配对时只传状态，手动开始前保持关闭。", systemImage: "lock.shield")
        Text("如果已经亮灯，先恢复到灯灭，等小爱空闲再操作。").foregroundStyle(.secondary)
      }
    }.font(.system(size: 12)).monospacedDigit().frame(maxWidth: .infinity, alignment: .leading)
      .padding(.vertical, 9).padding(.horizontal, 12)
      .background(Color.secondary.opacity(0.07), in: RoundedRectangle(cornerRadius: 9))
  }
}

extension Snapshot {
  mutating func populateDemo(_ index: Int) {
    if index == 6 {
      self = Snapshot()
      return
    }
    if index == 7 || index == 8 {
      mode = 0
      ready = false
      locked = true
      why = 5
      last = 5
      held = index == 7 ? 2500 : 5000
      verified = index == 8
      mute = "reported"
      if index == 8 {
        control = "native_signal"
        detail = 23
        sent = 213
        played = 8
        overlap = 7
      }
    }
    if index == 4 {
      locked = true
      mute = "unconfirmed"
    }
    if !locked {
      mute = "released"
      held = 5000
      released = true
      verified = true
    }
    let muted = mute == "reported"
    let unknown = index == 4
    let v = unknown ? 255 : (muted ? 1 : 0)
    let native = control.hasPrefix("native")
    board = BoardReport(
      known: !unknown, elapsed: 62000, readMs: 51, sourceMic: v, sourceMark: v,
      sourceLED: unknown ? 65535 : (muted ? 7 : 0), currentMute: muted, deviceHold: held,
      muteEdges: muted && index != 7 ? 1 : 0, releaseEdges: index == 7 ? 0 : 1,
      wakeEdges: native ? 1 : 0,
      muteAt: muted && index != 7 ? 56690 : 0, releaseAt: index == 7 ? 0 : 7050,
      wakeAt: native ? 56689 : 0, sensorAge: unknown ? 720 : 125, deviceLocked: locked,
      sourceSequence: 204)
  }
}
