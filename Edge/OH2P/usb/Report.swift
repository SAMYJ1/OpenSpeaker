import Foundation

struct Entry: Equatable, Identifiable {
  let id: Int
  let time: Int
  let code: Int
  var label: String { Self.names[code] ?? "不可识别" }
  var seconds: String { String(format: "+%03d s", time) }
  var fault: Bool {
    (49...60).contains(code) || (70...87).contains(code) || code == 89
      || [
        9, 11, 12, 13, 14, 15, 17, 19, 21, 26, 27, 28, 29, 30, 33, 34,
        35, 37, 39, 41, 43, 45, 47, 63,
      ].contains(code)
  }
  var wait: Bool { [20, 22, 23, 24].contains(code) }
  static let names: [Int: String] = [
    1: "USB 诊断接口准备就绪", 2: "进入 S99 状态服务", 3: "诊断主程序已启动",
    4: "开始交叉核对启动分区", 5: "启动参数指明了系统分区名", 6: "启动参数给出了分区编号",
    7: "根设备使用通用别名", 8: "启动参数未指定根设备", 9: "根设备标识不支持",
    10: "已识别第 0 组", 11: "未取得内核启动参数", 12: "无法确认启动槽位",
    13: "启动目标不符或标识冲突", 14: "数字分区与挂载信息不一致或缺失",
    15: "系统版本或原厂文件不匹配", 16: "版本和原厂音频文件核验通过",
    17: "未取得有效的本地许可", 18: "已加载本次许可", 19: "UBI 分区标识不支持",
    20: "等待设备自行校时", 21: "授权已过期或剩余时间不足", 22: "等待音频服务状态目录",
    23: "等待私网 IPv4 地址", 24: "尚未找到与 Mac 同网段的接口",
    25: "连续两次就绪检查通过", 26: "启动等待超时", 27: "时钟退回授权期之前",
    28: "连接前复核未通过", 29: "读取网络接口失败", 30: "配对身份或证书检查未通过",
    31: "双端证书和期限核验通过", 32: "尝试连接 Mac", 33: "TCP 连接被拒绝",
    34: "TCP 连接超时", 35: "TCP 连接其他错误", 36: "TCP 连接已建立",
    37: "TLS 握手或对端身份检查未通过", 38: "TLS 身份验证通过", 39: "未收到 Mac 就绪确认",
    40: "Mac 已确认就绪", 41: "无法建立状态目录监听", 42: "开始状态观察",
    43: "状态会话中断", 44: "设备结束状态观察", 45: "会话中授权已到期",
    46: "诊断进程被取消", 47: "网络或目标主机不可达", 48: "设备时钟进入有效期",
    49: "启动参数格式异常", 50: "未取得挂载记录", 51: "无法唯一确定系统挂载",
    52: "未确认只读 SquashFS 根文件系统", 53: "根设备与实际挂载不一致",
    54: "未取得 MTD 分区表", 55: "分区记录重复或格式异常", 56: "实际挂载未对应到 system0",
    57: "分区容量与 40 MiB 不符", 58: "分区设备信息不完整", 59: "内核设备名与 system0 不符",
    60: "块设备编号与挂载记录不符", 61: "已定位覆盖层下的只读系统", 62: "已定位直接挂载的只读系统",
    63: "复核时系统挂载已变化",
    64: "开始核对实际挂载", 65: "检查直接挂载的根目录", 66: "检查覆盖层下的 /rom",
    67: "根目录使用覆盖层", 68: "识别到被覆盖的初始内存根目录", 69: "识别到临时目录覆盖层",
    70: "挂载对象只是文件系统的子目录", 71: "检查对象仍是启动用的 rootfs",
    72: "检查对象是内存文件系统", 73: "检查对象是 UBIFS", 74: "检查对象是 ext 系列文件系统",
    75: "检查对象是另一层覆盖文件系统", 76: "文件系统类型不在支持范围内",
    77: "挂载点标为可写", 78: "挂载点的只读标志不明确", 79: "超级块标为可写", 80: "超级块的只读标志不明确",
    81: "覆盖层目录组合无法确认", 82: "多条根挂载记录无法消除歧义",
    83: "无法取得打开目录的内核信息", 84: "打开目录与挂载表的编号不符",
    85: "实际文件系统类型与挂载表不符", 86: "实际设备号与挂载表不符",
    87: "内核未确认该目录只读", 88: "目录身份与内核记录一致", 89: "无法只读打开待核对目录",
    90: "文件系统类型为 SquashFS", 91: "挂载点标为只读", 92: "超级块标为只读", 93: "挂载了完整文件系统的根目录",
  ]
}

struct Report {
  let second: Int
  let total: Int
  let entries: [Entry]
  init?(_ raw: [UInt8]) {
    guard raw.count == 64, Array(raw[0..<5]) == [79, 83, 66, 50, 2] else { return nil }
    func u32(_ p: Int) -> UInt32 {
      var n: UInt32 = 0
      for i in 0..<4 { n |= UInt32(raw[p + i]) << UInt32(8 * i) }
      return n
    }
    var crc = UInt32.max
    for b in raw.prefix(60) {
      crc ^= UInt32(b)
      for _ in 0..<8 { crc = crc & 1 == 1 ? (crc >> 1) ^ 0xedb8_8320 : crc >> 1 }
    }
    guard ~crc == u32(60) else { return nil }
    let start = Int(raw[5])
    let size = Int(raw[6])
    total = Int(raw[7])
    second = Int(u32(8))
    guard (1...64).contains(total), (1...16).contains(size), start % 16 == 0, start + size <= total,
      size == min(16, total - start), second <= 65535,
      raw[(12 + 3 * size)..<60].allSatisfy({ $0 == 0 })
    else { return nil }
    var a = [Entry]()
    for i in 0..<size {
      let pos = 12 + 3 * i
      let t = Int(raw[pos]) + 256 * Int(raw[pos + 1])
      let c = Int(raw[pos + 2])
      guard Entry.names[c] != nil, t <= second, t >= (a.last?.time ?? 0),
        (start + i == 0) == (c == 1)
      else { return nil }
      a.append(Entry(id: start + i, time: t, code: c))
    }
    entries = a
  }
}

struct Timeline {
  private(set) var rows = [Entry]()
  private var indexed = [Int: Entry]()
  private(set) var fresh = false
  private(set) var second: Int?
  private(set) var expected = 0
  var complete: Bool { expected > 0 && rows.count == expected }
  var diagnosis: Entry? {
    // A late second page can arrive first. Until the set is complete, do
    // not label a missed or failed stage. Keep the specific failure visible
    // when it is followed by a compatibility code (14, 12, 28 or 43).
    guard complete else { return nil }
    if rows.last?.fault == true,
      let specific = rows.first(where: { (70...87).contains($0.code) || $0.code == 89 })
    {
      return specific
    }
    let relevant =
      rows.last(where: { $0.fault && ![12, 14, 28, 43].contains($0.code) })
      ?? rows.last(where: { $0.fault && ![12, 43].contains($0.code) })
    if let relevant, rows.last?.fault == true { return relevant }
    if let last = rows.last, [26, 46].contains(last.code),
      let waiting = rows.last(where: { $0.wait })
    {
      return waiting
    }
    return rows.last
  }
  mutating func accept(_ page: Report) -> Bool {
    if let last = second, page.second < last { self = Timeline() }
    guard page.total >= expected else { return false }
    var copy = indexed
    for e in page.entries {
      if let prior = copy[e.id], prior != e { return false }
      copy[e.id] = e
    }
    let ordered = copy.values.sorted { $0.id < $1.id }
    for (a, b) in zip(ordered, ordered.dropFirst()) where a.time > b.time { return false }
    if let last = second, page.second > last { fresh = true }
    second = page.second
    indexed = copy
    expected = page.total
    if fresh { rows = ordered }
    return true
  }
  mutating func disconnected() {
    fresh = false
    second = nil
    indexed.removeAll()
    expected = 0
    rows.removeAll()
  }
  var mountDetails: [MountDetail] {
    guard complete else { return [] }
    let seen = Set(rows.map(\.code))
    guard seen.contains(64) else { return [] }
    return MountDetail.describe(seen)
  }
  var text: String {
    rows.map { "\($0.seconds)  [\($0.code)]  \($0.label)" }.joined(separator: "\n")
  }
}

// Keep display text local. A status code can never carry an arbitrary path.
// A mismatch on any recheck takes precedence over an earlier good reading.
struct MountDetail: Equatable {
  let title: String
  let value: String
  let warning: Bool
  static func describe(_ seen: Set<Int>) -> [MountDetail] {
    func detail(_ title: String, _ options: [(Int, String, Bool)]) -> MountDetail {
      if let first = options.first(where: { seen.contains($0.0) }) {
        return MountDetail(title: title, value: first.1, warning: first.2)
      }
      return MountDetail(title: title, value: "未确认", warning: false)
    }
    return [
      detail("检查对象", [(66, "底层 /rom", false), (65, "根目录 /", false)]),
      detail("内部路径", [(70, "子目录", true), (93, "完整根目录", false)]),
      detail(
        "文件系统",
        [
          (71, "rootfs", true), (72, "内存文件系统", true), (73, "UBIFS", true), (74, "ext 系列", true),
          (75, "覆盖层", true), (76, "不支持", true), (90, "SquashFS", false),
        ]),
      detail("挂载点", [(77, "可写", true), (78, "标志异常", true), (91, "只读", false)]),
      detail("超级块", [(79, "可写", true), (80, "标志异常", true), (92, "只读", false)]),
    ]
  }
}
