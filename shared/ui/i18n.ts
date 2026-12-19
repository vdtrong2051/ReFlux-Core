/**
 * ReFlux S1 — Centralized Localization Dictionary (OC-06C.Fix01).
 * Default locale: `vi-VN`. Includes structured `en-US` dictionary for future switching.
 * Backend enums, identifiers, and protocol fields are NEVER mutated—translated only at presentation.
 */

export type LocaleCode = 'vi-VN' | 'en-US';

export const STATUS_LABELS: Record<LocaleCode, Record<string, string>> = {
  'vi-VN': {
    LOADING: 'Đang tải',
    INITIALIZING: 'Đang khởi tạo',
    READY: 'Sẵn sàng',
    RUNNING: 'Đang mô phỏng',
    PAUSED: 'Đã tạm dừng',
    STOPPED: 'Đã kết thúc',
    FAILED: 'Lỗi mô phỏng',
    WAITING: 'Chờ kích hoạt',
    ACTIVE: 'Đang diễn ra',
    RESTORED: 'Đã khôi phục',
    NONE: 'Không có sự kiện',
    IDLE: 'Chờ điều động',
    ASSIGNED: 'Đã giao nhiệm vụ',
    TAKEOFF: 'Đang cất cánh',
    TRANSIT: 'Đang di chuyển',
    ON_MISSION: 'Đang thực hiện nhiệm vụ',
    RETURNING: 'Đang quay về',
    LANDING: 'Đang hạ cánh',
    CHARGING: 'Đang sạc pin',
    HIBERNATING: 'Ngủ đông',
    UNAVAILABLE: 'Không khả dụng',
    FAULT: 'Sự cố thiết bị',
    CONFIGURED_ONLY: 'Đã cấu hình',
    ONLINE: 'Trực tuyến',
    OFFLINE: 'Ngoại tuyến',
    DEGRADED: 'Suy giảm',
    HEALTHY: 'Bình thường',
    UNKNOWN: 'Chưa xác định',
    COMMAND: 'UAV chỉ huy',
    NORMAL: 'Bình thường',
    LOW: 'Thấp',
    MEDIUM: 'Trung bình',
    HIGH: 'Cao',
    CRITICAL: 'Nghiêm trọng',
    SUPPORTED: 'Hỗ trợ đầy đủ',
    PARTIAL: 'Hỗ trợ một phần',
    ENABLED: 'Đang bật',
    LOCAL_ONLY: 'Chỉ cục bộ',
    DISABLED: 'Đang tắt',
    DRAFT: 'Nháp',
    SCHEDULED: 'Đã lên lịch',
    RESTORING: 'Đang khôi phục',
    CANCELLED: 'Đã hủy',
    REJECTED: 'Bị từ chối',
    GREEN_EXTENSION: 'Kéo dài pha xanh an toàn',
    REQUEST_ONLY: 'Chỉ ghi nhận yêu cầu',
    NOMINAL_HIERARCHY: 'Phân cấp chuẩn',
    LOCAL_AUTONOMY: 'Tự chủ cục bộ',
  },
  'en-US': {
    LOADING: 'Loading',
    INITIALIZING: 'Initializing',
    READY: 'Ready',
    RUNNING: 'Running',
    PAUSED: 'Paused',
    STOPPED: 'Stopped',
    FAILED: 'Failed',
    WAITING: 'Waiting',
    ACTIVE: 'Active',
    RESTORED: 'Restored',
    NONE: 'No event',
    IDLE: 'Idle',
    ASSIGNED: 'Assigned',
    TAKEOFF: 'Taking off',
    TRANSIT: 'In transit',
    ON_MISSION: 'On mission',
    RETURNING: 'Returning',
    LANDING: 'Landing',
    CHARGING: 'Charging',
    HIBERNATING: 'Hibernating',
    UNAVAILABLE: 'Unavailable',
    FAULT: 'Faulted',
    CONFIGURED_ONLY: 'Configured only',
    ONLINE: 'Online',
    OFFLINE: 'Offline',
    DEGRADED: 'Degraded',
    HEALTHY: 'Healthy',
    UNKNOWN: 'Unknown',
    COMMAND: 'Command UAV',
    NORMAL: 'Normal',
    LOW: 'Low',
    MEDIUM: 'Medium',
    HIGH: 'High',
    CRITICAL: 'Critical',
    SUPPORTED: 'Fully supported',
    PARTIAL: 'Partially supported',
    ENABLED: 'Enabled',
    LOCAL_ONLY: 'Local only',
    DISABLED: 'Disabled',
    DRAFT: 'Draft',
    SCHEDULED: 'Scheduled',
    RESTORING: 'Restoring',
    CANCELLED: 'Cancelled',
    REJECTED: 'Rejected',
    GREEN_EXTENSION: 'Safe green extension',
    REQUEST_ONLY: 'Request only',
  },
};

export const ROLE_LABELS: Record<LocaleCode, Record<string, string>> = {
  'vi-VN': {
    OBSERVER: 'Người quan sát',
    OPERATOR: 'Người vận hành',
    ADMIN: 'Quản trị viên',
  },
  'en-US': {
    OBSERVER: 'Observer',
    OPERATOR: 'Operator',
    ADMIN: 'Administrator',
  },
};

export const OPTIMIZER_MODE_LABELS: Record<LocaleCode, Record<string, { label: string; desc: string }>> = {
  'vi-VN': {
    DISABLED: { label: 'Tắt điều phối', desc: 'Chỉ mô phỏng giao thông cơ sở, không can thiệp tín hiệu hay tuyến.' },
    OBSERVE: { label: 'Chỉ quan sát', desc: 'Ước lượng trạng thái và phát hiện ùn tắc, không gửi lệnh điều khiển.' },
    MANUAL: { label: 'Điều phối có phê duyệt', desc: 'Sinh đề xuất tối ưu và chờ người vận hành duyệt trước khi thực thi.' },
    AUTOMATIC: { label: 'Điều phối tự động', desc: 'Tự động kiểm tra an toàn và thực thi lệnh tối ưu trong mô phỏng.' },
  },
  'en-US': {
    DISABLED: { label: 'Disabled', desc: 'Run baseline traffic only with no optimization actions.' },
    OBSERVE: { label: 'Observe only', desc: 'Estimate traffic state and detect congestion without control side effects.' },
    MANUAL: { label: 'Manual approval', desc: 'Generate proposals requiring operator approval before execution.' },
    AUTOMATIC: { label: 'Automatic control', desc: 'Validate safety constraints and execute optimization automatically.' },
  },
};

export const CONNECTION_LABELS: Record<LocaleCode, Record<string, string>> = {
  'vi-VN': {
    loading: 'Đang kết nối',
    connected: 'Đã kết nối',
    stale: 'Dữ liệu trễ',
    disconnected: 'Mất kết nối',
    unavailable: 'Không khả dụng',
    error: 'Lỗi kết nối',
  },
  'en-US': {
    loading: 'Connecting',
    connected: 'Connected',
    stale: 'Stale',
    disconnected: 'Disconnected',
    unavailable: 'Unavailable',
    error: 'Connection error',
  },
};

export const UAV_ROLE_LABELS: Record<LocaleCode, Record<string, string>> = {
  'vi-VN': {
    COMMAND: 'UAV chỉ huy',
    COMMAND_UAV: 'UAV chỉ huy',
    SCOUT: 'UAV trinh sát',
    GUIDE: 'UAV hướng dẫn',
    SIGNAL: 'UAV điều tiết giao thông',
    MEMBER: 'UAV thành viên',
    MEMBER_UAV: 'UAV thành viên',
  },
  'en-US': {
    COMMAND: 'Command UAV',
    COMMAND_UAV: 'Command UAV',
    SCOUT: 'Scout UAV',
    GUIDE: 'Guide UAV',
    SIGNAL: 'Signal UAV',
    MEMBER: 'Member UAV',
    MEMBER_UAV: 'Member UAV',
  },
};

export const DEVICE_TYPE_LABELS: Record<LocaleCode, Record<string, string>> = {
  'vi-VN': {
    IOC: 'Trung tâm điều hành IOC',
    GUARD_STATION: 'Trạm gác khu vực',
    EDGE_STATION: 'Trạm gác biên',
    CONTROL_CABINET: 'Tủ điều khiển hiện trường',
    COMMAND_UAV: 'UAV chỉ huy',
    MEMBER_UAV: 'UAV thành viên',
    GUIDE_UAV: 'UAV hướng dẫn',
    SCOUT_UAV: 'UAV trinh sát',
    SIGNAL_UAV: 'UAV điều tiết tín hiệu',
    FIXED_CAMERA: 'Camera cố định',
    CCTV_CAMERA: 'Camera cố định',
    RGBD_CAMERA: 'Camera độ sâu RGB-D',
    UAV_CAMERA: 'Camera trên UAV',
    TRAFFIC_SENSOR: 'Cảm biến giao thông',
    TRAFFIC_DETECTOR: 'Cảm biến giao thông',
    FIXED_TRAFFIC_SIGNAL: 'Đèn tín hiệu cố định',
    TRAFFIC_LIGHT: 'Đèn tín hiệu giao thông',
    TEMPORARY_TRAFFIC_SIGNAL: 'Đèn tín hiệu tạm thời',
    VARIABLE_MESSAGE_SIGN: 'Biển báo điện tử VMS',
    DIRECTIONAL_BOARD: 'Bảng chỉ hướng động',
    UAV_DOCK: 'Trạm đỗ và sạc UAV',
    COMMUNICATION_NODE: 'Nút truyền thông',
  },
  'en-US': {
    IOC: 'IOC Center',
    GUARD_STATION: 'Guard Station',
    EDGE_STATION: 'Edge Station',
    CONTROL_CABINET: 'Control Cabinet',
    COMMAND_UAV: 'Command UAV',
    MEMBER_UAV: 'Member UAV',
    GUIDE_UAV: 'Guide UAV',
    SCOUT_UAV: 'Scout UAV',
    SIGNAL_UAV: 'Signal UAV',
    FIXED_CAMERA: 'Fixed Camera',
    CCTV_CAMERA: 'Fixed CCTV Camera',
    RGBD_CAMERA: 'RGB-D Camera',
    UAV_CAMERA: 'UAV Camera',
    TRAFFIC_SENSOR: 'Traffic Sensor',
    TRAFFIC_DETECTOR: 'Traffic Detector',
    FIXED_TRAFFIC_SIGNAL: 'Fixed Traffic Signal',
    TRAFFIC_LIGHT: 'Traffic Signal',
    TEMPORARY_TRAFFIC_SIGNAL: 'Temporary Traffic Signal',
    VARIABLE_MESSAGE_SIGN: 'Variable Message Sign',
    DIRECTIONAL_BOARD: 'Directional Board',
    UAV_DOCK: 'UAV Dock',
    COMMUNICATION_NODE: 'Communication Node',
  },
};

export const EVENT_KIND_LABELS: Record<LocaleCode, Record<string, string>> = {
  'vi-VN': {
    SESSION_ACTION: 'Thao tác phiên mô phỏng',
    SESSION_SPEED_CHANGED: 'Thay đổi tốc độ mô phỏng',
    SESSION_MAP_SWITCHED: 'Chuyển đổi khu vực bản đồ',
    OPTIMIZER_MODE_CHANGED: 'Thay đổi chế độ điều phối',
    OPTIMIZER_DECISION_APPROVED: 'Phê duyệt đề xuất tối ưu',
    OPTIMIZER_DECISION_REJECTED: 'Từ chối đề xuất tối ưu',
    UAV_MISSION_DISPATCHED: 'Điều động nhiệm vụ UAV',
    SIGNAL_COMMAND_RESULT: 'Kết quả điều khiển đèn tín hiệu',
    VMS_COMMAND_RESULT: 'Kết quả cập nhật biển VMS',
    COMMAND_SUBMITTED: 'Gửi lệnh điều khiển',
    COMMAND_APPROVED: 'Phê duyệt lệnh điều khiển',
    MANAGED_EVENT_UPDATED: 'Cập nhật sự kiện vận hành',
    COMMAND_REJECTED: 'Lệnh bị từ chối (phiên/revision cũ)',
    AUTH_REJECTED: 'Từ chối xác thực / quyền hạn',
    FIELD_TASK_CREATED: 'Giao nhiệm vụ hiện trường',
    FIELD_TASK_STATUS: 'Cập nhật nhiệm vụ hiện trường',
    FIELD_REPORT_SUBMITTED: 'Gửi báo cáo hiện trường',
    FIELD_REPORT_CONFIRMED: 'Xác nhận báo cáo hiện trường',
  },
  'en-US': {
    SESSION_ACTION: 'Simulation session action',
    SESSION_SPEED_CHANGED: 'Playback speed changed',
    SESSION_MAP_SWITCHED: 'Map switched',
    OPTIMIZER_MODE_CHANGED: 'Optimizer mode changed',
    OPTIMIZER_DECISION_APPROVED: 'Proposal approved',
    OPTIMIZER_DECISION_REJECTED: 'Proposal rejected',
    UAV_MISSION_DISPATCHED: 'UAV mission dispatched',
    SIGNAL_COMMAND_RESULT: 'Signal command result',
    VMS_COMMAND_RESULT: 'VMS command result',
    COMMAND_SUBMITTED: 'Command submitted',
    COMMAND_APPROVED: 'Command approved',
    MANAGED_EVENT_UPDATED: 'Operational event updated',
  },
};

export const PROVENANCE_LABELS: Record<LocaleCode, Record<string, string>> = {
  'vi-VN': {
    MAP_NATIVE_BOUND: 'Gắn mạng bản đồ gốc',
    SIMULATED: 'Mô phỏng',
    SIMULATED_OVERLAY: 'Lớp mô phỏng',
    MODELED_NATIVE_LANE: 'Làn bản đồ gốc',
    MODELED_GD2_NOT_SURVEYED: 'Mô hình hóa (chưa khảo sát thực địa)',
    SUMO_LIVE_WS_V2: 'Dữ liệu SUMO trực tiếp',
    PLACEHOLDER_PROXY: 'Hình đại diện tạm',
  },
  'en-US': {
    MAP_NATIVE_BOUND: 'Native map bound',
    SIMULATED: 'Simulated',
    SIMULATED_OVERLAY: 'Simulated overlay',
    MODELED_NATIVE_LANE: 'Modeled native lane',
    MODELED_GD2_NOT_SURVEYED: 'Modeled (not field-surveyed)',
    SUMO_LIVE_WS_V2: 'Live SUMO stream',
    PLACEHOLDER_PROXY: 'Placeholder proxy',
  },
};

export const EVENT_CASE_LABELS: Record<LocaleCode, Record<string, { name: string; impact: string }>> = {
  'vi-VN': {
    construction: {
      name: 'Thi công trên cầu Hòa Xuân',
      impact: 'Đóng một số làn xe và giới hạn tốc độ trong khu vực thi công.',
    },
    diff: {
      name: 'Sự kiện lễ hội sông Hàn (DIFF)',
      impact: 'Hạn chế lưu thông trên các nhánh cầu phục vụ tổ chức sự kiện.',
    },
    flood: {
      name: 'Ngập cục bộ ven sông Hàn',
      impact: 'Giảm tốc độ giới hạn trên các đoạn đường bị ảnh hưởng ngập nước.',
    },
    highway: {
      name: 'Sự cố trên hành lang cao tốc Túy Loan',
      impact: 'Giảm mạnh năng lực thông qua tại đoạn xảy ra sự cố, có thể hình thành hàng đợi dài.',
    },
  },
  'en-US': {
    construction: {
      name: 'Hoa Xuan Bridge construction',
      impact: 'Closes selected lanes and applies speed caps inside the work zone.',
    },
    diff: {
      name: 'Han River DIFF event',
      impact: 'Restricts bridge approaches during scheduled event periods.',
    },
    flood: {
      name: 'Han River localized flooding',
      impact: 'Caps speed across affected flooded segments.',
    },
    highway: {
      name: 'Tuy Loan highway incident',
      impact: 'Severely reduces capacity at the incident link, causing queue build-up.',
    },
  },
};

export const EVENT_MECHANISM_VI: Record<string, string> = {
  construction: 'Đóng làn hoặc giới hạn tốc độ qua TraCI, theo dõi chồng lấp và kiểm tra readback.',
  traffic_incident: 'Giảm năng lực lưu thông và giới hạn tốc độ tạm thời qua TraCI, có kiểm tra readback.',
  flooding: 'Giới hạn tốc độ theo cấu hình trên các làn/đoạn bị ngập qua TraCI và readback.',
  special_event: 'Hạn chế làn/đoạn đường và hỗ trợ khuyến cáo chuyển hướng VMS.',
  camera_failure: 'Đánh dấu camera mục tiêu ngoại tuyến/lỗi trên hạ tầng và khôi phục nguyên trạng.',
  communication_failure: 'Kích hoạt chế độ tự chủ cục bộ khi mất liên lạc IOC và khôi phục khi kết nối lại.',
  signal_failure: 'Chuyển sang chế độ dự phòng chu kỳ cố định an toàn và khôi phục khi hết sự cố.',
  emergency_vehicle: 'Xác thực mục tiêu và ghi nhận yêu cầu ưu tiên kéo dài pha xanh an toàn (hỗ trợ một phần).',
  adverse_weather: 'Gắn ràng buộc vận hành mô phỏng cho thiết bị/UAV theo gió và tầm nhìn (giả định mô phỏng).',
};

export const UI_TERMS: Record<LocaleCode, Record<string, string>> = {
  'vi-VN': {
    PREFLIGHT: 'Kiểm tra trước khi chạy',
    FALLBACK: 'Chế độ dự phòng',
    RELIABLE_WS_V2_RING: 'Nhật ký điều hành',
    LIVE_SNAPSHOT: 'Dữ liệu trực tiếp',
  },
  'en-US': {
    PREFLIGHT: 'Preflight check',
    FALLBACK: 'Fallback mode',
    RELIABLE_WS_V2_RING: 'Operations log',
    LIVE_SNAPSHOT: 'Live snapshot',
  },
};

export function tStatus(code: string | null | undefined, locale: LocaleCode = 'vi-VN'): string {
  if (!code) return locale === 'vi-VN' ? 'Chưa có dữ liệu' : 'No data';
  return STATUS_LABELS[locale][code] ?? STATUS_LABELS[locale][code.toUpperCase()] ?? code;
}

export function tRole(code: string | null | undefined, locale: LocaleCode = 'vi-VN'): string {
  if (!code) return locale === 'vi-VN' ? 'Đang xác thực' : 'Authenticating';
  return ROLE_LABELS[locale][code] ?? code;
}

export function tConn(code: string | null | undefined, locale: LocaleCode = 'vi-VN'): string {
  if (!code) return locale === 'vi-VN' ? 'Không rõ' : 'Unknown';
  return CONNECTION_LABELS[locale][code] ?? code;
}

export function tUavRole(code: string | null | undefined, locale: LocaleCode = 'vi-VN'): string {
  if (!code) return locale === 'vi-VN' ? 'UAV' : 'UAV';
  return UAV_ROLE_LABELS[locale][code] ?? UAV_ROLE_LABELS[locale][code.toUpperCase()] ?? code;
}

export function tDeviceType(code: string | null | undefined, locale: LocaleCode = 'vi-VN'): string {
  if (!code) return locale === 'vi-VN' ? 'Thiết bị' : 'Device';
  return DEVICE_TYPE_LABELS[locale][code] ?? DEVICE_TYPE_LABELS[locale][code.toUpperCase()] ?? code;
}

export function tEventKind(code: string | null | undefined, locale: LocaleCode = 'vi-VN'): string {
  if (!code) return locale === 'vi-VN' ? 'Sự kiện' : 'Event';
  return EVENT_KIND_LABELS[locale][code] ?? code;
}

export function tProvenance(code: string | null | undefined, locale: LocaleCode = 'vi-VN'): string {
  if (!code) return locale === 'vi-VN' ? 'Chưa rõ' : 'Unknown';
  return PROVENANCE_LABELS[locale][code] ?? code;
}

export function fmtDurationVi(seconds: number | null | undefined): string {
  if (seconds == null || !Number.isFinite(seconds)) return 'Chưa có dữ liệu';
  if (seconds < 60) return `${seconds.toLocaleString('vi-VN', { maximumFractionDigits: 1, minimumFractionDigits: 1 })} giây`;
  const m = Math.floor(seconds / 60);
  const s = Math.round(seconds % 60);
  return `${m} phút ${s} giây`;
}

export function fmtActionSummaryVi(kind: string, payload: Record<string, unknown>): string {
  const actMap: Record<string, string> = {
    start: 'Bắt đầu mô phỏng',
    pause: 'Tạm dừng mô phỏng',
    resume: 'Tiếp tục mô phỏng',
    step: 'Tiến một bước',
    reset: 'Đặt lại mô phỏng',
    stop: 'Dừng mô phỏng',
  };
  if (kind === 'SESSION_ACTION') {
    const a = String(payload.action ?? '');
    return actMap[a] ?? `Thao tác: ${a}`;
  }
  if (kind === 'SESSION_SPEED_CHANGED') {
    return `Tốc độ mô phỏng: ${Number(payload.playback_rate ?? 1).toLocaleString('vi-VN')}×`;
  }
  if (kind === 'SESSION_MAP_SWITCHED') {
    const mk = String(payload.map_key ?? '').toUpperCase();
    const prof = payload.profile ? ` (${String(payload.profile)})` : '';
    return `Chuyển sang bản đồ ${mk}${prof}`;
  }
  if (kind === 'OPTIMIZER_MODE_CHANGED') {
    const m = String(payload.mode ?? '');
    return `Chế độ điều phối: ${OPTIMIZER_MODE_LABELS['vi-VN'][m]?.label ?? m}`;
  }
  if (kind === 'UAV_MISSION_DISPATCHED') {
    return `Đã giao nhiệm vụ ${String(payload.mission_id ?? '')}`;
  }
  if (kind === 'OPTIMIZER_DECISION_APPROVED') return `Đã phê duyệt quyết định ${String(payload.decision_id ?? '')}`;
  if (kind === 'OPTIMIZER_DECISION_REJECTED') return `Đã từ chối quyết định ${String(payload.decision_id ?? '')}`;
  if (kind === 'MANAGED_EVENT_UPDATED') {
    const ev = (payload.event as Record<string, unknown> | undefined) ?? {};
    const nm = String(ev.name ?? '');
    const st = tStatus(String(ev.status ?? ''));
    return nm ? `${nm} — ${st}` : st;
  }
  return tEventKind(kind);
}
