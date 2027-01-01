import Foundation

struct Entry: Equatable, Identifiable {
  let id: Int
  let time: Int
  let code: Int
  var label: String { Self.names[code] ?? "不可识别" }
  var seconds: String { String(format: "+%03d s", time) }
  var detailFault: Bool {
    (95...99).contains(code) || (114...117).contains(code) || (119...131).contains(code)
      || [103, 104, 108, 109, 133, 134, 137, 140, 141, 144, 147, 149, 152].contains(code)
  }
  var fault: Bool {
    detailFault || (49...60).contains(code) || (70...87).contains(code) || code == 89
      || [
        9, 11, 12, 13, 14, 15, 17, 19, 21, 26, 27, 28, 29, 30, 33, 34,
        35, 37, 39, 41, 43, 45, 47, 63,
      ].contains(code)
  }
  var wait: Bool { [20, 22, 23, 24, 118, 139, 148].contains(code) }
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
    77: "挂载点标志为 rw", 78: "挂载点的只读标志不明确", 79: "超级块标为可写", 80: "超级块的只读标志不明确",
    81: "覆盖层目录组合无法确认", 82: "多条根挂载记录无法消除歧义",
    83: "无法取得打开目录的内核信息", 84: "打开目录与挂载表的编号不符",
    85: "实际文件系统类型与挂载表不符", 86: "实际设备号与挂载表不符",
    87: "目录只读位及补充证据不足", 88: "目录身份与内核记录一致", 89: "无法只读打开待核对目录",
    90: "文件系统类型为 SquashFS", 91: "挂载点标为只读", 92: "超级块标为只读", 93: "挂载了完整文件系统的根目录",
    94: "开始复核挂载点与超级块的不同标志", 95: "当前布局不适用混合标志复核",
    96: "未取得根目录挂载汇总", 97: "挂载汇总有歧义或损坏", 98: "挂载汇总的来源或类型不一致",
    99: "挂载汇总未确认只读", 100: "内核挂载汇总为只读",
    101: "目录只读位已设置", 102: "目录只读位未设置", 103: "内核权限查询报告可写",
    104: "内核权限查询没有确认只读", 105: "内核确认文件系统只读（EROFS）", 106: "实际只读状态复核通过",
    107: "挂载来源与 MTD 设备号匹配", 108: "实际块设备不属于预期的 MTD 类型", 109: "挂载源名称与设备编号不符",
    110: "分区表确认唯一的 40 MiB system0", 111: "内核设备名、容量和设备号匹配",
    112: "连接前再次检查身份和网络", 113: "开始观察前再次检查系统身份",
    114: "音箱型号、版本或发布通道不匹配", 115: "系统构建目标不匹配", 116: "无法读取原厂音频组件", 117: "原厂音频组件摘要不一致",
    118: "状态目录类型不符，正在等待", 119: "未能安全读取许可文件", 120: "临时许可格式或地址异常",
    121: "设备端临时身份无法加载", 122: "设备证书名称或有效期不匹配", 123: "本轮信任证书无法加载",
    124: "Mac 身份记录缺失或不匹配", 125: "TLS 握手超时", 126: "对端证书验证失败", 127: "协议或对端身份不匹配",
    128: "内核状态监听器无法创建", 129: "无法监听音频状态目录", 130: "状态事件流失效或中断", 131: "本轮没有取得采样",
    132: "部分音频状态未知，仍禁止收音", 133: "本轮许可在复核时失效或变化",
    134: "未能验证共享音频组件", 135: "已验证共享路由、采集程序和唤醒词表",
    136: "RC6 已配对，等待 Mac 操作", 137: "RC6 受控语音会话已中断",
    138: "RC6 会话正常结束",
    139: "RC7 已就绪，等待机主发起配对", 140: "设备身份无效或已过期",
    141: "未能打开临时配对端口", 142: "本次 Mac 邀请已通过核验",
    143: "已建立认证连接，收音默认关闭", 144: "本轮未完成，已关闭收发",
    145: "本轮正常结束", 146: "已回到本机等待状态",
    147: "本轮未能确认禁麦条件", 148: "正在等待匹配的 Mac 邀请",
    149: "配对窗口关闭，未收到匹配邀请", 150: "已忽略本次开机使用过的邀请",
    151: "家庭版的四项更新设置已核对", 152: "实际更新设置与家庭版不符",
    153: "家庭版等待局域网连接", 154: "已连接到家庭版 Mac",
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
  var effectiveReview: Bool { rows.contains { $0.code == 94 } }
  func isFault(_ entry: Entry) -> Bool {
    if entry.code == 77 && effectiveReview { return false }
    return entry.fault
  }
  var incompleteSensors: Bool { rows.contains { $0.code == 132 } }
  var reviewDetails: [MountDetail] {
    guard complete && effectiveReview else { return [] }
    let codes = Set(rows.map(\.code))
    let ambiguous = !codes.isDisjoint(with: [
      52, 63, 78, 79, 80, 82, 83, 84, 85, 86, 87, 89, 95, 96, 97, 98, 99, 103, 104,
    ])
    let summaryInvalid = !codes.isDisjoint(with: [96, 97, 98, 99])
    let policyDenied = !codes.isDisjoint(with: [103, 104])
    return [
      MountDetail(
        title: "目录只读位", value: codes.contains(102) ? "未设置" : codes.contains(101) ? "已设置" : "待核验",
        warning: codes.contains(102) && ambiguous),
      MountDetail(
        title: "挂载汇总", value: summaryInvalid ? "不符" : codes.contains(100) ? "只读" : "待核验",
        warning: summaryInvalid),
      MountDetail(
        title: "内核权限查询", value: policyDenied ? "未通过" : codes.contains(105) ? "只读 EROFS" : "待核验",
        warning: policyDenied),
      MountDetail(
        title: "实际只读", value: ambiguous ? "未通过" : codes.contains(106) ? "已确认" : "待核验",
        warning: ambiguous),
      MountDetail(
        title: "系统分区",
        value: codes.contains(12) || codes.contains(63)
          ? "未确认" : codes.contains(10) ? "第 0 组" : "待核验",
        warning: codes.contains(12) || codes.contains(63)),
    ]
  }
  var diagnosis: Entry? {
    // A late second page can arrive first. Until the set is complete, do
    // not label a missed or failed stage. Keep the specific failure visible
    // when it is followed by a compatibility code (14, 12, 28 or 43).
    guard complete else { return nil }
    // USB lists first occurrences only. Explain a failed initial attempt,
    // without interpreting a historical failure as a live status.
    if rows.last?.code == 146, rows.contains(where: { $0.code == 144 }),
      !rows.contains(where: { $0.code == 145 }),
      let cause = rows.last(where: { $0.code != 144 && isFault($0) })
    {
      return cause
    }
    if rows.last?.fault == true, let specific = rows.first(where: { $0.detailFault }) {
      return specific
    }
    if rows.last?.fault == true,
      let specific = rows.first(where: {
        ((70...87).contains($0.code) || $0.code == 89) && isFault($0)
      })
    {
      return specific
    }
    let relevant =
      rows.last(where: { isFault($0) && ![12, 14, 28, 43].contains($0.code) })
      ?? rows.last(where: { isFault($0) && ![12, 43].contains($0.code) })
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
      detail("挂载点", [(77, "标志 rw", !seen.contains(106)), (78, "标志异常", true), (91, "只读", false)]),
      detail("超级块", [(79, "可写", true), (80, "标志异常", true), (92, "只读", false)]),
    ]
  }
}
