from datetime import datetime, timezone
from app.database import engine, SessionLocal
import app.database_model as dbm
from app.security import hash_password, hash_secret

def seed_database():
    print("Resetowanie tabel w bazie danych")

    odp = input("Czy na pewno wyczyscic i zresetowac baze? [T/N]: ").upper()

    if odp == "T": 
        dbm.Base.metadata.drop_all(bind=engine)
        dbm.Base.metadata.create_all(bind=engine)

        db = SessionLocal()


        try:
            print("Uzupelnienie bazy danymi testowymi")

            machine = dbm.Machine(
                machine_id="KR001",
                address="Krakow, ul. Warszawska 24",
                service_locker_id="KR001_SRV1",
                is_service_open=False
            )
            db.add(machine)

            tech = dbm.Technician(
                full_name="Jan Nowak",
                phone_number="500600700"
            )
            db.add(tech)

            secure_pass = hash_password("test!test!123")
            courier = dbm.Courier(
                courier_login="test",
                password_hash=secure_pass,
                token_session=None
            )
            db.add(courier)

            pkg1 = dbm.Package(
                package_number=111111111,
                recipient_phone="600111222",
                target_machine_id = "KR001",
                status="AWAITING_RECIPIENT",
                courier_login=None,
                created_at=datetime.now(timezone.utc)
            )
            pkg2 = dbm.Package(
                package_number=222222222,
                recipient_phone="600333444",
                target_machine_id = "KR001",
                status="AWAITING_COURIER",
                courier_login=None,
                created_at=datetime.now(timezone.utc)
            )
            db.add_all([pkg1, pkg2])

            lockers = [
                dbm.Locker(locker_id="KR001_POX1", machine_id="KR001", status="AVAILABLE", package_number=None, pin_code=None),
                dbm.Locker(locker_id="KR001_POX2", machine_id="KR001", status="OCCUPIED", package_number=111111111, pin_code=hash_secret("123456")),
                dbm.Locker(locker_id="KR001_POX3", machine_id="KR001", status="AVAILABLE", package_number=None, pin_code=None),
                dbm.Locker(locker_id="KR001_POX4", machine_id="KR001", status="OCCUPIED", package_number=222222222, pin_code=None),
                dbm.Locker(locker_id="KR001_POX5", machine_id="KR001", status="AVAILABLE", package_number=None, pin_code=None),
            ]
            db.add_all(lockers)

            db.commit()

            print("\nBaza danych zostala pomyslnie zasilona!")

        except Exception as e:
            db.rollback()
            print(f"Blad podczas tworzenia danych {e}")

        finally:
            db.close()

    else:
        print("Przerwano akcje")

if __name__=='__main__':
    seed_database()
