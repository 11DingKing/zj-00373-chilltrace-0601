from sqlalchemy import Column, Integer, String, Float, DateTime, ForeignKey, Enum as SAEnum
from sqlalchemy.orm import relationship, declarative_base
from datetime import datetime
import enum

Base = declarative_base()


class TransportMethod(str, enum.Enum):
    REFRIGERATED_TRAIN = "冷藏班列"
    REFRIGERATED_TRUCK = "冷藏车"


class ShipmentStatus(str, enum.Enum):
    IN_TRANSIT = "在途"
    ARRIVED = "已到港"
    UNLOADING = "卸车中"
    DISPATCH_COMPLETE = "分拨完成"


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
    dispatch_completed_at = Column(DateTime, nullable=True)

    fruit_category = relationship("FruitCategory", back_populates="shipments")
    temperature_readings = relationship("TemperatureReading", back_populates="shipment", order_by="TemperatureReading.recorded_at")
    chain_breaks = relationship("ChainBreak", back_populates="shipment")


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

    shipment = relationship("ColdChainShipment", back_populates="chain_breaks")
