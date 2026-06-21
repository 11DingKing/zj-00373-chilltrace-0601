from sqlalchemy import Column, Integer, String, Float, DateTime, ForeignKey, Enum as SAEnum, Text
from sqlalchemy.orm import relationship, declarative_base
from datetime import datetime
import enum

Base = declarative_base()


class TransportMethod(str, enum.Enum):
    REFRIGERATED_TRAIN = "冷藏班列"
    REFRIGERATED_TRUCK = "冷藏车"


class ShipmentStatus(str, enum.Enum):
    IN_TRANSIT = "在途"
    ARRIVED = "到仓"
    UNLOADING = "卸车中"
    WAITING_TRANSFER = "待转运"
    TRANSFERRING = "转运中"
    DISPATCH_COMPLETE = "已分拨"


class AlarmType(str, enum.Enum):
    TEMPERATURE_EXCEED = "温度超标"
    DEVICE_OFFLINE = "设备断联"
    UNLOADING_DELAY = "卸车延误"


class DisposalStatus(str, enum.Enum):
    PENDING_ASSIGN = "待分派"
    IN_PROGRESS = "处置中"
    PENDING_REVIEW = "待复核"
    CLOSED = "已闭环"


class DisposalRole(str, enum.Enum):
    WAREHOUSE = "仓储负责人"
    TRANSPORT = "运输负责人"


class FruitCategory(Base):
    __tablename__ = "fruit_categories"

    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String(50), unique=True, nullable=False)
    min_temp = Column(Float, nullable=False)
    max_temp = Column(Float, nullable=False)

    shipments = relationship("ColdChainShipment", back_populates="fruit_category")


class ColdChainShipment(Base):
    __tablename__ = "cold_chain_shipments"

    id = Column(Integer, primary_key=True, autoincrement=True)
    batch_no = Column(String(50), unique=True, nullable=False)
    transport_method = Column(SAEnum(TransportMethod), nullable=False)
    fruit_category_id = Column(Integer, ForeignKey("fruit_categories.id"), nullable=False)
    origin = Column(String(100), nullable=False)
    destination = Column(String(100), nullable=False)
    preservation_methods = Column(String(200), nullable=False)
    status = Column(SAEnum(ShipmentStatus), default=ShipmentStatus.IN_TRANSIT, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)
    arrived_at = Column(DateTime, nullable=True)
    unloading_started_at = Column(DateTime, nullable=True)
    unloading_completed_at = Column(DateTime, nullable=True)
    transfer_started_at = Column(DateTime, nullable=True)
    dispatch_completed_at = Column(DateTime, nullable=True)

    fruit_category = relationship("FruitCategory", back_populates="shipments")
    temperature_readings = relationship("TemperatureReading", back_populates="shipment", order_by="TemperatureReading.recorded_at")
    chain_breaks = relationship("ChainBreak", back_populates="shipment")
    alarms = relationship("Alarm", back_populates="shipment")
    disposal_orders = relationship("DisposalOrder", back_populates="shipment")
    disconnection_periods = relationship("DisconnectionPeriod", order_by="DisconnectionPeriod.disconnected_at")


class TemperatureReading(Base):
    __tablename__ = "temperature_readings"

    id = Column(Integer, primary_key=True, autoincrement=True)
    shipment_id = Column(Integer, ForeignKey("cold_chain_shipments.id"), nullable=False)
    temperature = Column(Float, nullable=False)
    recorded_at = Column(DateTime, default=datetime.utcnow)

    shipment = relationship("ColdChainShipment", back_populates="temperature_readings")


class ChainBreak(Base):
    __tablename__ = "chain_breaks"

    id = Column(Integer, primary_key=True, autoincrement=True)
    shipment_id = Column(Integer, ForeignKey("cold_chain_shipments.id"), nullable=False)
    temperature = Column(Float, nullable=False)
    lower_bound = Column(Float, nullable=False)
    upper_bound = Column(Float, nullable=False)
    detected_at = Column(DateTime, default=datetime.utcnow)
    is_temperature_break = Column(Integer, default=1)

    shipment = relationship("ColdChainShipment", back_populates="chain_breaks")


class DisconnectionPeriod(Base):
    __tablename__ = "disconnection_periods"

    id = Column(Integer, primary_key=True, autoincrement=True)
    shipment_id = Column(Integer, ForeignKey("cold_chain_shipments.id"), nullable=False)
    alarm_id = Column(Integer, ForeignKey("alarms.id"), nullable=True)
    disconnected_at = Column(DateTime, nullable=False)
    reconnected_at = Column(DateTime, nullable=True)
    duration_minutes = Column(Float, nullable=True)
    penalty_minutes = Column(Float, nullable=True)
    is_active = Column(Integer, default=1)
    last_check_at = Column(DateTime, default=datetime.utcnow)

    shipment = relationship("ColdChainShipment", back_populates="disconnection_periods")
    alarm = relationship("Alarm")


class Alarm(Base):
    __tablename__ = "alarms"

    id = Column(Integer, primary_key=True, autoincrement=True)
    shipment_id = Column(Integer, ForeignKey("cold_chain_shipments.id"), nullable=False)
    alarm_type = Column(SAEnum(AlarmType), nullable=False)
    description = Column(Text, nullable=True)
    temperature = Column(Float, nullable=True)
    lower_bound = Column(Float, nullable=True)
    upper_bound = Column(Float, nullable=True)
    chain_break_id = Column(Integer, ForeignKey("chain_breaks.id"), nullable=True)
    triggered_at = Column(DateTime, default=datetime.utcnow)
    resolved = Column(String(20), default="未处置")

    shipment = relationship("ColdChainShipment", back_populates="alarms")
    chain_break = relationship("ChainBreak")
    disposal_orders = relationship("DisposalOrder", back_populates="alarm")


class DisposalOrder(Base):
    __tablename__ = "disposal_orders"

    id = Column(Integer, primary_key=True, autoincrement=True)
    alarm_id = Column(Integer, ForeignKey("alarms.id"), nullable=False)
    shipment_id = Column(Integer, ForeignKey("cold_chain_shipments.id"), nullable=False)
    order_no = Column(String(50), unique=True, nullable=False)
    status = Column(SAEnum(DisposalStatus), default=DisposalStatus.PENDING_ASSIGN, nullable=False)
    assigned_role = Column(SAEnum(DisposalRole), nullable=True)
    assignee = Column(String(50), nullable=True)
    assigned_at = Column(DateTime, nullable=True)
    recheck_temperature = Column(Float, nullable=True)
    remedial_actions = Column(Text, nullable=True)
    affects_priority_dispatch = Column(String(10), nullable=True)
    handled_at = Column(DateTime, nullable=True)
    handler = Column(String(50), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    closed_at = Column(DateTime, nullable=True)

    alarm = relationship("Alarm", back_populates="disposal_orders")
    shipment = relationship("ColdChainShipment", back_populates="disposal_orders")
    review_records = relationship("ReviewRecord", back_populates="disposal_order", cascade="all, delete-orphan")


class ReviewRecord(Base):
    __tablename__ = "review_records"

    id = Column(Integer, primary_key=True, autoincrement=True)
    disposal_order_id = Column(Integer, ForeignKey("disposal_orders.id"), nullable=False)
    reviewer = Column(String(50), nullable=False)
    review_result = Column(String(20), nullable=False)
    review_comment = Column(Text, nullable=True)
    reviewed_at = Column(DateTime, default=datetime.utcnow)

    disposal_order = relationship("DisposalOrder", back_populates="review_records")
