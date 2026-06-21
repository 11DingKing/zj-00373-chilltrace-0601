import sys
import os
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(__file__))

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from models import (
    Base, FruitCategory, ColdChainShipment, TemperatureReading, ChainBreak,
    TransportMethod, ShipmentStatus, Alarm, DisposalOrder, ReviewRecord,
    AlarmType, DisposalStatus, DisposalRole,
)
import uuid

DB_PATH = os.path.join(os.path.dirname(__file__), "chilltrace.db")
if os.path.exists(DB_PATH):
    os.remove(DB_PATH)

engine = create_engine(f"sqlite:///{DB_PATH}", connect_args={"check_same_thread": False})
SessionLocal = sessionmaker(bind=engine)
Base.metadata.create_all(bind=engine)

db = SessionLocal()
now = datetime.utcnow()

fruits = [
    FruitCategory(name="榴莲", min_temp=12.0, max_temp=16.0),
    FruitCategory(name="山竹", min_temp=4.0, max_temp=8.0),
    FruitCategory(name="芒果", min_temp=10.0, max_temp=13.0),
    FruitCategory(name="龙眼", min_temp=1.0, max_temp=5.0),
    FruitCategory(name="火龙果", min_temp=5.0, max_temp=10.0),
]
db.add_all(fruits)
db.commit()

for fc in fruits:
    db.refresh(fc)

shipments_data = [
    {
        "batch_no": "CC-TH-DL-20260618-001",
        "transport_method": TransportMethod.REFRIGERATED_TRAIN,
        "fruit_category": fruits[0],
        "origin": "泰国尖竹汶",
        "destination": "广西凭祥口岸",
        "preservation_methods": "插电式冷藏箱",
        "status": ShipmentStatus.IN_TRANSIT,
        "created_at": now - timedelta(hours=36),
        "temps": [13.2, 14.1, 14.8, 15.0, 14.3, 13.9, 14.5, 14.2, 18.5, 14.0, 13.8],
        "temp_offset_hours": 3,
    },
    {
        "batch_no": "CC-VN-MG-20260619-002",
        "transport_method": TransportMethod.REFRIGERATED_TRUCK,
        "fruit_category": fruits[2],
        "origin": "越南前江省",
        "destination": "云南河口口岸",
        "preservation_methods": "自发电冷藏车组",
        "status": ShipmentStatus.IN_TRANSIT,
        "created_at": now - timedelta(hours=18),
        "temps": [11.0, 10.5, 10.8, 11.2, 10.9, 10.3, 10.7],
        "temp_offset_hours": 2,
    },
    {
        "batch_no": "CC-MY-SZ-20260617-003",
        "transport_method": TransportMethod.REFRIGERATED_TRAIN,
        "fruit_category": fruits[1],
        "origin": "马来西亚彭亨",
        "destination": "广西钦州港",
        "preservation_methods": "液氮锁鲜",
        "status": ShipmentStatus.UNLOADING,
        "created_at": now - timedelta(hours=72),
        "arrived_at": now - timedelta(hours=6),
        "unloading_started_at": now - timedelta(hours=5),
        "temps": [5.0, 5.3, 4.8, 5.1, 4.9, 5.5, 6.0, 9.2, 5.2, 5.0, 4.7, 5.8, 5.1, 4.5, 5.3],
        "temp_offset_hours": 4,
    },
    {
        "batch_no": "CC-TH-LY-20260619-004",
        "transport_method": TransportMethod.REFRIGERATED_TRUCK,
        "fruit_category": fruits[3],
        "origin": "泰国清迈",
        "destination": "云南磨憨口岸",
        "preservation_methods": "插电式冷藏箱+液氮备用",
        "status": ShipmentStatus.WAITING_TRANSFER,
        "created_at": now - timedelta(hours=30),
        "arrived_at": now - timedelta(hours=5),
        "unloading_started_at": now - timedelta(hours=4, minutes=30),
        "unloading_completed_at": now - timedelta(hours=2),
        "temps": [2.5, 3.0, 2.8, 3.2, 2.1, 2.9, 3.5, 3.1, 2.7],
        "temp_offset_hours": 3,
    },
    {
        "batch_no": "CC-ID-LZG-20260618-006",
        "transport_method": TransportMethod.REFRIGERATED_TRAIN,
        "fruit_category": fruits[4],
        "origin": "印尼雅加达",
        "destination": "广西防城港",
        "preservation_methods": "气调保鲜集装箱",
        "status": ShipmentStatus.TRANSFERRING,
        "created_at": now - timedelta(hours=60),
        "arrived_at": now - timedelta(hours=10),
        "unloading_started_at": now - timedelta(hours=9),
        "unloading_completed_at": now - timedelta(hours=7),
        "transfer_started_at": now - timedelta(hours=6),
        "temps": [6.8, 7.2, 7.0, 6.5, 7.3, 6.9, 7.1, 6.7, 7.5, 7.0],
        "temp_offset_hours": 5,
    },
    {
        "batch_no": "CC-VN-HL-20260616-005",
        "transport_method": TransportMethod.REFRIGERATED_TRAIN,
        "fruit_category": fruits[4],
        "origin": "越南平顺省",
        "destination": "广西东兴口岸",
        "preservation_methods": "自发电冷藏车组",
        "status": ShipmentStatus.DISPATCH_COMPLETE,
        "created_at": now - timedelta(hours=120),
        "arrived_at": now - timedelta(hours=48),
        "unloading_started_at": now - timedelta(hours=47),
        "unloading_completed_at": now - timedelta(hours=44),
        "transfer_started_at": now - timedelta(hours=43),
        "dispatch_completed_at": now - timedelta(hours=40),
        "temps": [6.5, 7.0, 6.8, 7.2, 6.3, 6.9, 7.5, 12.0, 7.1, 6.4, 7.0, 6.2, 7.3, 6.8],
        "temp_offset_hours": 8,
    },
]

for sd in shipments_data:
    s = ColdChainShipment(
        batch_no=sd["batch_no"],
        transport_method=sd["transport_method"],
        fruit_category_id=sd["fruit_category"].id,
        origin=sd["origin"],
        destination=sd["destination"],
        preservation_methods=sd["preservation_methods"],
        status=sd["status"],
        created_at=sd["created_at"],
        arrived_at=sd.get("arrived_at"),
        unloading_started_at=sd.get("unloading_started_at"),
        unloading_completed_at=sd.get("unloading_completed_at"),
        transfer_started_at=sd.get("transfer_started_at"),
        dispatch_completed_at=sd.get("dispatch_completed_at"),
    )
    db.add(s)
    db.flush()

    cat = sd["fruit_category"]
    for i, t in enumerate(sd["temps"]):
        recorded = sd["created_at"] + timedelta(hours=sd["temp_offset_hours"] * (i + 1))
        reading = TemperatureReading(shipment_id=s.id, temperature=t, recorded_at=recorded)
        db.add(reading)
        if t < cat.min_temp or t > cat.max_temp:
            cb = ChainBreak(
                shipment_id=s.id,
                temperature=t,
                lower_bound=cat.min_temp,
                upper_bound=cat.max_temp,
                detected_at=recorded,
            )
            db.add(cb)

db.commit()

# ── 报警与处置单种子数据 ──────────────────────────────────

def gen_order_no(ts: datetime) -> str:
    return f"CZ-{ts.strftime('%Y%m%d%H%M%S')}-{uuid.uuid4().hex[:6].upper()}"

shipments = db.query(ColdChainShipment).all()
shipment_map = {s.batch_no: s for s in shipments}

alarm_seeds = [
    {
        "batch": "CC-TH-DL-20260618-001",
        "type": AlarmType.TEMPERATURE_EXCEED,
        "desc": "温度超标：当前18.5℃，范围12~16℃",
        "temp": 18.5,
        "min": 12.0,
        "max": 16.0,
        "offset_hours": 30,
        "resolved": "已闭环",
        "disposal": {
            "status": DisposalStatus.CLOSED,
            "role": DisposalRole.TRANSPORT,
            "assignee": "张建国",
            "recheck_temp": 13.8,
            "actions": "停靠就近车站检查冷藏机组，发现制冷剂不足，补充R404A制冷剂后温度恢复正常。",
            "affects_dispatch": "否",
            "handler": "张建国",
            "reviewer": "李主管",
            "review_result": "通过",
            "review_comment": "处置及时，措施有效。",
        },
    },
    {
        "batch": "CC-TH-DL-20260618-001",
        "type": AlarmType.DEVICE_OFFLINE,
        "desc": "设备断联：冷链箱1号传感器超过30分钟无数据",
        "offset_hours": 20,
        "resolved": "已闭环",
        "disposal": {
            "status": DisposalStatus.CLOSED,
            "role": DisposalRole.TRANSPORT,
            "assignee": "王德海",
            "actions": "列车员现场检查确认传感器松动，重新插拔接线后恢复通讯。",
            "affects_dispatch": "否",
            "handler": "王德海",
            "reviewer": "李主管",
            "review_result": "通过",
        },
    },
    {
        "batch": "CC-MY-SZ-20260617-003",
        "type": AlarmType.TEMPERATURE_EXCEED,
        "desc": "温度超标：当前9.2℃，范围4~8℃",
        "temp": 9.2,
        "min": 4.0,
        "max": 8.0,
        "offset_hours": 24,
        "resolved": "待复核",
        "disposal": {
            "status": DisposalStatus.PENDING_REVIEW,
            "role": DisposalRole.WAREHOUSE,
            "assignee": "陈志明",
            "recheck_temp": 5.2,
            "actions": "卸车后立即转移至应急冷库预冷2小时，温度已回归正常范围。",
            "affects_dispatch": "是",
            "handler": "陈志明",
        },
    },
    {
        "batch": "CC-TH-LY-20260619-004",
        "type": AlarmType.UNLOADING_DELAY,
        "desc": "卸车延误：用时150分钟，超过阈值120分钟",
        "offset_hours": 2,
        "resolved": "处置中",
        "disposal": {
            "status": DisposalStatus.IN_PROGRESS,
            "role": DisposalRole.WAREHOUSE,
            "assignee": "刘志强",
        },
    },
    {
        "batch": "CC-VN-HL-20260616-005",
        "type": AlarmType.TEMPERATURE_EXCEED,
        "desc": "温度超标：当前12.0℃，范围5~10℃",
        "temp": 12.0,
        "min": 5.0,
        "max": 10.0,
        "offset_hours": 60,
        "resolved": "已闭环",
        "disposal": {
            "status": DisposalStatus.CLOSED,
            "role": DisposalRole.TRANSPORT,
            "assignee": "赵永强",
            "recheck_temp": 7.1,
            "actions": "冷藏车组临时故障，切换备用制冷机组，40分钟后温度稳定。",
            "affects_dispatch": "是",
            "handler": "赵永强",
            "reviewer": "王经理",
            "review_result": "通过",
            "review_comment": "分拨优先级下调一档，已安排下游客户沟通。",
        },
    },
    {
        "batch": "CC-VN-MG-20260619-002",
        "type": AlarmType.DEVICE_OFFLINE,
        "desc": "设备断联：车载GPS信号丢失超过15分钟",
        "offset_hours": 5,
        "resolved": "待分派",
        "disposal": {
            "status": DisposalStatus.PENDING_ASSIGN,
        },
    },
]

for seed in alarm_seeds:
    s = shipment_map.get(seed["batch"])
    if not s:
        continue

    alarm_time = now - timedelta(hours=seed["offset_hours"])
    alarm = Alarm(
        shipment_id=s.id,
        alarm_type=seed["type"],
        description=seed["desc"],
        temperature=seed.get("temp"),
        lower_bound=seed.get("min"),
        upper_bound=seed.get("max"),
        triggered_at=alarm_time,
        resolved=seed["resolved"],
    )
    db.add(alarm)
    db.flush()

    dp = seed["disposal"]
    order = DisposalOrder(
        alarm_id=alarm.id,
        shipment_id=s.id,
        order_no=gen_order_no(alarm_time),
        status=dp["status"],
        assigned_role=dp.get("role"),
        assignee=dp.get("assignee"),
        assigned_at=alarm_time + timedelta(minutes=10) if dp.get("assignee") else None,
        recheck_temperature=dp.get("recheck_temp"),
        remedial_actions=dp.get("actions"),
        affects_priority_dispatch=dp.get("affects_dispatch"),
        handled_at=alarm_time + timedelta(hours=2) if dp.get("handler") else None,
        handler=dp.get("handler"),
        created_at=alarm_time,
        closed_at=alarm_time + timedelta(hours=5) if dp["status"] == DisposalStatus.CLOSED else None,
    )
    db.add(order)
    db.flush()

    if dp.get("reviewer"):
        review = ReviewRecord(
            disposal_order_id=order.id,
            reviewer=dp["reviewer"],
            review_result=dp.get("review_result", "通过"),
            review_comment=dp.get("review_comment"),
            reviewed_at=alarm_time + timedelta(hours=4, minutes=30),
        )
        db.add(review)

db.commit()
db.close()

print(f"✅ 种子数据已写入 {DB_PATH}")
print("  - 5 个水果品类（榴莲/山竹/芒果/龙眼/火龙果）")
print("  - 6 批冷链货：2 批在途、1 批卸车中、1 批待转运、1 批转运中、1 批已分拨")
print("  - 含温度采集与断链记录")
print("  - 6 条报警记录：温度超标/设备断联/卸车延误")
print("  - 6 张处置单：涵盖待分派/处置中/待复核/已闭环 各状态")
print("  - 3 条复核记录")
