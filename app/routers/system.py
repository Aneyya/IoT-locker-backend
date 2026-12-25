import logging, secrets
from datetime import datetime, timedelta, timezone
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session
from database import get_db
import database_model as dbm
import schemas as sch
import security as sec

router = APIRouter()
logger = logging.getLogger(__name__)

# System
@router.get("/api/machines/{machine_id}/lockers", tags=["Maszyna IoT"], response_model=sch.MachineStatusResponse)
def get_machine_lockers(
    machine_id: str,
    api_key: str = Depends(sec.verify_rasp_machine_access),
    db: Session = Depends(get_db)):

    logger.info(f"Pobieranie stanu skrytek dla maszyny {machine_id}")

    machine = db.query(dbm.Machine).filter(dbm.Machine.machine_id == machine_id).first()
    if not machine:
        logger.warning(f"Nie znaleziono maszyny {machine_id} podczas pobierania skrytek")
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, 
            detail=f"Maszyna {machine_id} nie istnieje w bazie"
        )

    lockers = db.query(dbm.Locker).filter(dbm.Locker.machine_id == machine_id).all()

    return {
        "machine_id": machine_id,
        "service_locker_id": machine.service_locker_id,
        "is_service_open": machine.is_service_open,
        "lockers": [{"locker_id": l.locker_id, "status": l.status} for l in lockers]
    }

# Admin
@router.post("/api/auth/technician-verify", tags=["Admin"], response_model=sch.TechnicianPinResponse)
def verify_technician(
    payload: sch.TechnicianVerifyRequest,
    api_key: str = Depends(sec.verify_admin_api_key),
    db: Session = Depends(get_db)):

    logger.info(f"Proba weryfikacji technika {payload.full_name} na maszynie {payload.machine_id}")

    machine = db.query(dbm.Machine).filter(dbm.Machine.machine_id == payload.machine_id).first()
    if not machine:
        logger.warning(f"Przerwana weryfikacja technika: maszyna {payload.machine_id} nie istnieje")
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, 
            detail=f"Maszyna {payload.machine_id} nie istnieje w bazie"
        )

    technician = db.query(dbm.Technician).filter(dbm.Technician.full_name == payload.full_name).first()
    if not technician:
        logger.warning(f"Nieudana weryfikacja technika {payload.full_name} na maszynie {payload.machine_id}")
        try: 
            fail_log = dbm.ServiceLog(
                machine_id=payload.machine_id,
                tech_id=None,
                action="REMOTE_VERIFY_FAILED"
            )
            db.add(fail_log)
            db.commit()

        except Exception as e:
            db.rollback()
            logger.error("Blad bazy danych podczas zapisu logu nieudanej weryfikacji technika", exc_info=True)
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Krytyczny blad bazy danych podczas zapisu"
            )

        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, 
            detail="Bledne dane technika"
        )

    pin_code, pin_code_hash = sec.generate_pin_code()
    expires_at = datetime.now(timezone.utc) + timedelta(minutes=10)

    try:
        technician.pin_code_hash = pin_code_hash
        technician.pin_expires_at = expires_at
        success_log = dbm.ServiceLog(
            machine_id=payload.machine_id,
            tech_id=technician.tech_id,
            action="REMOTE_VERIFY_PIN_SENT"
        )
        db.add(success_log)
        db.commit()
    except Exception as e:
        db.rollback()
        logger.error("Blad bazy danych podczas zapisu PIN technika", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Krytyczny blad bazy danych podczas zapisu"
        )

    # KOMENTARZ DO PROJEKTU 
    # W KOMERCYJNEJ WERSJI SYSTEMU W TYM MIEJSCU NASTAPILOBY WYWOLANIE API ZEWNETRZNEGO OPERATORA BRAMKI SMS
    logger.info(f"[PROJEKT - POWIADOMIENIE SMS] Do: {technician.phone_number} | Technik: {technician.full_name}"
                f" Wygenerowany kod PIN technika: {pin_code}")
    

    return {
        "success": True,
        "message": "Wyslano jednorazowy kod PIN na numer serwisanta",
        "machine_id": payload.machine_id
    }

@router.post("/api/auth/technician-confirm", tags=["Admin"], response_model=sch.TechnicianVerifyResponse)
def confirm_technician(
    payload: sch.TechnicianConfirmRequest,
    api_key: str = Depends(sec.verify_admin_api_key),
    db: Session = Depends(get_db)):

    machine = db.query(dbm.Machine).filter(dbm.Machine.machine_id == payload.machine_id).first()
    if not machine:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, 
            detail=f"Maszyna {payload.machine_id} nie istnieje w bazie"
        )

    technician = db.query(dbm.Technician).filter(dbm.Technician.full_name == payload.full_name).first()
    if not technician or not technician.pin_code_hash or not technician.pin_expires_at:
        logger.warning(f"Weryfikacja przerwana: brak aktywnego kodu PIN dla technika {payload.full_name}")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Brak aktywnego kodu PIN dla tego serwisanta"
        )

    now = datetime.now(timezone.utc).replace(tzinfo=None)
    if technician.pin_expires_at < now:
        technician.pin_code_hash = None
        technician.pin_expires_at = None
        fail_log = dbm.ServiceLog(
            machine_id=payload.machine_id,
            tech_id=technician.tech_id,
            action="REMOTE_VERIFY_PIN_EXPIRED"
        )
        db.add(fail_log)
        db.commit()
        logger.warning(f"Weryfikacja przerwana: kod PIN wygasl dla technika {technician.tech_id}")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Kod PIN wygasl. Rozpocznij weryfikacje ponownie"
        )

    provided_hash = sec.hash_secret(payload.pin_code)
    if not secrets.compare_digest(technician.pin_code_hash, provided_hash):
        technician.pin_code_hash = None
        technician.pin_expires_at = None
        fail_log = dbm.ServiceLog(
            machine_id=payload.machine_id,
            tech_id=technician.tech_id,
            action="REMOTE_VERIFY_PIN_FAILED"
        )
        db.add(fail_log)
        db.commit()
        logger.warning(f"Weryfikacja przerwana: bledny kod PIN od serwisanta {technician.tech_id} na maszynie {payload.machine_id}")
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Bledny kod PIN. Weryfikacja przerwana"
        )

    try:
        technician.pin_code_hash = None
        technician.pin_expires_at = None
        machine.is_service_open = True
        success_log = dbm.ServiceLog(
            machine_id=payload.machine_id,
            tech_id=technician.tech_id,
            action="REMOTE_VERIFY_SUCCESS"
        )
        db.add(success_log)
        db.commit()
        logger.info(f"Odblokowano tryb serwisowy na maszynie {payload.machine_id} dla technika {technician.full_name} (po weryfikacji PIN)")
    except Exception:
        db.rollback()
        logger.error(f"Blad bazy danych podczas odblokowywania trybu serwisowego na maszynie {payload.machine_id}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Krytyczny blad bazy danych podczas zapisu"
        )

    return {
        "access_granted": True, 
        "message": "Tryb serwisowy odblokowany",
        "machine_id": payload.machine_id, 
        "service_locker": machine.service_locker_id
    }

#Endpoint czysto prototypowy przez brak czujników na skrytkach
@router.post("/api/machines/{machine_id}/service-close", tags=["Admin"], response_model=sch.SuccessResponse)
def close_service_locker(
    machine_id: str,
    api_key: str = Depends(sec.verify_admin_api_key),
    db: Session = Depends(get_db)):
    
    logger.info(f"Zamykanie skrytki serwisowej na maszynie {machine_id}")

    machine = db.query(dbm.Machine).filter(dbm.Machine.machine_id == machine_id).first()
    if not machine:
        logger.warning(f"Nie znaleziono maszyny {machine_id} podczas zamykania skrytki serwisowej")
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, 
            detail=f"Maszyna {machine_id} nie istnieje w bazie"
        )

    if not machine.is_service_open:
        logger.warning(f"Tryb serwisowy na maszynie {machine_id} nie jest otwarty")
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, 
            detail=f"Tryb serwisowy na maszynie {machine_id} nie jest otwarty"
        )
    
    try:
        success_close_log = dbm.ServiceLog(
            machine_id=machine_id,
            tech_id=None,
            action = "SERVICE_CLOSE_SUCCESS"
        )
        db.add(success_close_log)
        machine.is_service_open = False

        db.commit()
        logger.info(f"Skrytka serwisowa na maszynie {machine_id} zostala zamknieta")
        
    except Exception as e:
        db.rollback()
        logger.error(f"Blad bazy danych podczas zamykania skrytki serwisowej na maszynie {machine_id}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Krytyczny blad bazy danych podczas zapisu"
        )
    
    return {"success": True, "message": "Zamykam skrytke"}
