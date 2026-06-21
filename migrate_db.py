import os
from sqlalchemy import create_engine, text

DATABASE_URL = "sqlite:///./chilltrace.db"
engine = create_engine(DATABASE_URL, connect_args={"check_same_thread": False})

def migrate():
    print("开始数据库迁移...")

    with engine.connect() as conn:
        try:
            result = conn.execute(text("SELECT name FROM sqlite_master WHERE type='table' AND name='disconnection_periods'"))
            if result.fetchone() is None:
                print("创建 disconnection_periods 表...")
                conn.execute(text("""
                    CREATE TABLE disconnection_periods (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        shipment_id INTEGER NOT NULL,
                        alarm_id INTEGER,
                        disconnected_at DATETIME NOT NULL,
                        reconnected_at DATETIME,
                        duration_minutes FLOAT,
                        penalty_minutes FLOAT,
                        is_active INTEGER DEFAULT 1,
                        last_check_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                        FOREIGN KEY (shipment_id) REFERENCES cold_chain_shipments (id),
                        FOREIGN KEY (alarm_id) REFERENCES alarms (id)
                    )
                """))
                print("✓ disconnection_periods 表创建成功")
            else:
                print("✓ disconnection_periods 表已存在")

            try:
                conn.execute(text("SELECT is_temperature_break FROM chain_breaks LIMIT 1"))
                print("✓ is_temperature_break 列已存在")
            except Exception:
                print("添加 is_temperature_break 列到 chain_breaks 表...")
                conn.execute(text("""
                    ALTER TABLE chain_breaks ADD COLUMN is_temperature_break INTEGER DEFAULT 1
                """))
                print("✓ is_temperature_break 列添加成功")

            conn.commit()
            print("\n🎉 数据库迁移完成！")

        except Exception as e:
            print(f"\n❌ 迁移失败: {e}")
            conn.rollback()
            raise

if __name__ == "__main__":
    migrate()
