import sys
import os
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(__file__))

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from models import Base, FruitCategory, ColdChainShipment, TemperatureReading, ChainBreak, TransportMethod, ShipmentStatus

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
        "status": ShipmentStatus.ARRIVED,
        "created_at": now - timedelta(hours=72),
        "arrived_at": now - timedelta(hours=6),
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
        "status": ShipmentStatus.ARRIVED,
        "created_at": now - timedelta(hours=30),
        "arrived_at": now - timedelta(hours=2),
        "temps": [2.5, 3.0, 2.8, 3.2, 2.1, 2.9, 3.5, 3.1, 2.7],
        "temp_offset_hours": 3,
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
db.close()

print(f"✅ 种子数据已写入 {DB_PATH}")
print("  - 5 个水果品类（榴莲/山竹/芒果/龙眼/火龙果）")
print("  - 5 批冷链货：2 批在途、2 批已到港、1 批分拨完成")
print("  - 含温度采集与断链记录")
