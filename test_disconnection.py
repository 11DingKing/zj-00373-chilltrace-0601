import sys
import os
from datetime import datetime, timedelta
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

sys.path.insert(0, os.path.dirname(__file__))

from models import Base, FruitCategory, ColdChainShipment, TemperatureReading, DisconnectionPeriod, Alarm
from main import (
    DISCONNECTION_THRESHOLD_MINUTES,
    DISCONNECTION_PENALTY_MULTIPLIER,
    EXPECTED_SAMPLING_INTERVAL_MINUTES,
    _check_and_create_disconnection,
    _resolve_disconnection,
    _calculate_shipment_metrics,
    _generate_timeline,
)

DATABASE_URL = "sqlite:///./test_chilltrace.db"
engine = create_engine(DATABASE_URL, connect_args={"check_same_thread": False})
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base.metadata.drop_all(bind=engine)
Base.metadata.create_all(bind=engine)


def test_disconnection_detection():
    print("=" * 60)
    print("测试 1: 断联检测功能")
    print("=" * 60)

    db = SessionLocal()

    cat = FruitCategory(name="山竹", min_temp=5.0, max_temp=10.0)
    db.add(cat)
    db.commit()

    shipment = ColdChainShipment(
        batch_no="TEST001",
        transport_method="冷藏车",
        fruit_category_id=cat.id,
        origin="泰国",
        destination="南宁",
        preservation_methods="冷链运输+冰袋",
    )
    db.add(shipment)
    db.commit()
    db.refresh(shipment)

    base_time = datetime(2024, 6, 1, 10, 0, 0)

    for i in range(5):
        reading = TemperatureReading(
            shipment_id=shipment.id,
            temperature=7.0,
            recorded_at=base_time + timedelta(minutes=i * 5),
        )
        db.add(reading)
    db.commit()

    gap_time = base_time + timedelta(minutes=5 * 5 + DISCONNECTION_THRESHOLD_MINUTES + 5)
    new_reading = TemperatureReading(
        shipment_id=shipment.id,
        temperature=7.5,
        recorded_at=gap_time,
    )
    db.add(new_reading)
    db.flush()

    disconnection = _check_and_create_disconnection(db, shipment.id, gap_time)
    print(f"  断联检测结果: {disconnection is not None}")
    assert disconnection is not None, "应该检测到断联"
    print(f"  断联开始时间: {disconnection.disconnected_at}")
    print(f"  断联检测时间: {gap_time}")

    disconnections = db.query(DisconnectionPeriod).filter(
        DisconnectionPeriod.shipment_id == shipment.id
    ).all()
    print(f"  断联记录数: {len(disconnections)}")

    alarms = db.query(Alarm).filter(
        Alarm.shipment_id == shipment.id,
        Alarm.alarm_type == "设备断联",
    ).all()
    print(f"  断联报警数: {len(alarms)}")
    assert len(alarms) > 0, "应该创建断联报警"
    print(f"  报警描述: {alarms[0].description}")

    db.commit()
    db.close()
    print("  ✓ 测试 1 通过")


def test_disconnection_recovery():
    print("\n" + "=" * 60)
    print("测试 2: 断联恢复与惩罚计算")
    print("=" * 60)

    db = SessionLocal()

    shipment = db.query(ColdChainShipment).filter(ColdChainShipment.batch_no == "TEST001").first()

    base_time = datetime(2024, 6, 1, 10, 0, 0)
    gap_time = base_time + timedelta(minutes=5 * 5 + DISCONNECTION_THRESHOLD_MINUTES + 5)
    recovery_time = gap_time + timedelta(minutes=30)

    resolved = _resolve_disconnection(db, shipment.id, recovery_time)
    print(f"  断联恢复结果: {resolved is not None}")
    assert resolved is not None, "应该恢复断联"
    print(f"  断联时长: {resolved.duration_minutes} 分钟")
    print(f"  惩罚时长: {resolved.penalty_minutes} 分钟")

    last_reading_time = base_time + timedelta(minutes=4 * 5)
    expected_duration = (recovery_time - last_reading_time).total_seconds() / 60
    expected_penalty = expected_duration * DISCONNECTION_PENALTY_MULTIPLIER
    print(f"  最后采样时间: {last_reading_time}")
    print(f"  恢复时间: {recovery_time}")
    print(f"  预期断联时长: {expected_duration} 分钟")
    print(f"  预期惩罚时长: {expected_penalty} 分钟")

    assert abs(resolved.duration_minutes - expected_duration) < 0.1, "断联时长计算错误"
    assert abs(resolved.penalty_minutes - expected_penalty) < 0.1, "惩罚时长计算错误"

    db.commit()
    db.close()
    print("  ✓ 测试 2 通过")


def test_compliance_rate_calculation():
    print("\n" + "=" * 60)
    print("测试 3: 达标率计算（含断联惩罚）")
    print("=" * 60)

    db = SessionLocal()

    shipment = db.query(ColdChainShipment).filter(ColdChainShipment.batch_no == "TEST001").first()

    metrics = _calculate_shipment_metrics(db, shipment)

    print(f"  总采样数: {metrics.effective_sampling_count}")
    print(f"  达标采样数: {metrics.compliant_sampling_count}")
    print(f"  超标次数: {metrics.temperature_break_count}")
    print(f"  断联次数: {metrics.disconnection_count}")
    print(f"  断联总时长: {metrics.total_disconnection_minutes} 分钟")
    print(f"  惩罚总时长: {metrics.total_penalty_minutes} 分钟")
    print(f"  惩罚前达标率: {metrics.rating_breakdown.compliant_rate_before_penalty}%")
    print(f"  最终达标率: {metrics.temperature_compliance_rate}%")
    print(f"  评级: {metrics.rating_breakdown.rating_level}")
    print(f"  评级说明: {metrics.rating_breakdown.rating_explanation}")

    expected_before_penalty = 100.0
    assert abs(metrics.rating_breakdown.compliant_rate_before_penalty - expected_before_penalty) < 0.1, "惩罚前达标率计算错误"

    final_rate = metrics.temperature_compliance_rate
    assert final_rate < expected_before_penalty, "最终达标率应该低于惩罚前达标率"
    print(f"  惩罚降低了达标率: {expected_before_penalty - final_rate:.2f} 个百分点")

    db.close()
    print("  ✓ 测试 3 通过")


def test_timeline_generation():
    print("\n" + "=" * 60)
    print("测试 4: 完整时间线生成")
    print("=" * 60)

    db = SessionLocal()

    shipment = db.query(ColdChainShipment).filter(ColdChainShipment.batch_no == "TEST001").first()
    shipment.arrived_at = datetime(2024, 6, 1, 14, 0, 0)
    db.commit()

    timeline = _generate_timeline(db, shipment)

    print(f"  时间线事件总数: {len(timeline)}")

    event_types = {}
    for event in timeline:
        event_type = event.event_type.value
        event_types[event_type] = event_types.get(event_type, 0) + 1

    print("  事件类型统计:")
    for etype, count in sorted(event_types.items()):
        print(f"    - {etype}: {count} 条")

    assert any(e.event_type.value == "disconnection_start" for e in timeline), "应该包含断联开始事件"
    assert any(e.event_type.value == "disconnection_end" for e in timeline), "应该包含断联结束事件"
    assert any(e.event_type.value == "temperature_reading" for e in timeline), "应该包含温度采样事件"
    assert any(e.event_type.value == "alarm_triggered" for e in timeline), "应该包含报警触发事件"
    assert any(e.event_type.value == "stage_change" for e in timeline), "应该包含阶段变更事件"

    print("\n  时间线详情（前10条）:")
    for i, event in enumerate(timeline[:10]):
        print(f"    {i+1}. [{event.timestamp.strftime('%H:%M:%S')}] {event.event_type.value} - {event.title}")
        if event.penalty_minutes:
            print(f"       惩罚: {event.penalty_minutes} 分钟")

    db.close()
    print("  ✓ 测试 4 通过")


def test_temperature_exceed_with_disconnection():
    print("\n" + "=" * 60)
    print("测试 5: 温度超标 + 断联 综合场景")
    print("=" * 60)

    db = SessionLocal()

    cat = db.query(FruitCategory).first()
    shipment2 = ColdChainShipment(
        batch_no="TEST002",
        transport_method="冷藏班列",
        fruit_category_id=cat.id,
        origin="越南",
        destination="长沙",
        preservation_methods="冷链运输+气调包装",
    )
    db.add(shipment2)
    db.commit()
    db.refresh(shipment2)

    base_time = datetime(2024, 6, 2, 8, 0, 0)

    for i in range(3):
        reading = TemperatureReading(
            shipment_id=shipment2.id,
            temperature=7.0,
            recorded_at=base_time + timedelta(minutes=i * 5),
        )
        db.add(reading)
    db.commit()

    reading = TemperatureReading(
        shipment_id=shipment2.id,
        temperature=12.0,
        recorded_at=base_time + timedelta(minutes=15),
    )
    db.add(reading)
    db.commit()

    gap_time = base_time + timedelta(minutes=15 + DISCONNECTION_THRESHOLD_MINUTES + 20)
    reading = TemperatureReading(
        shipment_id=shipment2.id,
        temperature=8.0,
        recorded_at=gap_time,
    )
    db.add(reading)
    db.flush()

    _check_and_create_disconnection(db, shipment2.id, gap_time)
    _resolve_disconnection(db, shipment2.id, gap_time)
    db.commit()

    metrics = _calculate_shipment_metrics(db, shipment2)

    print(f"  总采样数: {metrics.effective_sampling_count}")
    print(f"  温度达标: {metrics.compliant_sampling_count} 次")
    print(f"  温度超标: {metrics.temperature_break_count} 次")
    print(f"  断联次数: {metrics.disconnection_count}")
    print(f"  惩罚前达标率: {metrics.rating_breakdown.compliant_rate_before_penalty}%")
    print(f"  最终达标率: {metrics.temperature_compliance_rate}%")
    print(f"  评级: {metrics.rating_breakdown.rating_level}")

    timeline = _generate_timeline(db, shipment2)
    exceed_events = [e for e in timeline if e.event_type.value == "temperature_exceed"]
    disconnection_events = [e for e in timeline if "disconnection" in e.event_type.value]
    print(f"  温度超标事件: {len(exceed_events)} 条")
    print(f"  断联相关事件: {len(disconnection_events)} 条")

    assert metrics.temperature_break_count == 1, "应该有1次温度超标"
    assert metrics.disconnection_count == 1, "应该有1次断联"
    assert metrics.temperature_compliance_rate < 80, "综合惩罚后达标率应该较低"

    db.close()
    print("  ✓ 测试 5 通过")


def run_all_tests():
    print("\n" + "🚀 开始运行断联功能测试套件\n")

    try:
        test_disconnection_detection()
        test_disconnection_recovery()
        test_compliance_rate_calculation()
        test_timeline_generation()
        test_temperature_exceed_with_disconnection()

        print("\n" + "=" * 60)
        print("🎉 所有测试通过！")
        print("=" * 60)
        return True
    except AssertionError as e:
        print(f"\n❌ 测试失败: {e}")
        import traceback
        traceback.print_exc()
        return False
    except Exception as e:
        print(f"\n❌ 发生错误: {e}")
        import traceback
        traceback.print_exc()
        return False
    finally:
        if os.path.exists("./test_chilltrace.db"):
            os.remove("./test_chilltrace.db")


if __name__ == "__main__":
    success = run_all_tests()
    sys.exit(0 if success else 1)
