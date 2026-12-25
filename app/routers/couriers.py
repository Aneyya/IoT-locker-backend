import logging
from datetime import datetime, timedelta, timezone
from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from sqlalchemy.orm import Session
from database import get_db
import database_model as dbm
import schemas as sch
import security as sec

router = APIRouter()
sec_auth_token = HTTPBearer()
logger = logging.getLogger(__name__)

def get_current_courier(
    credentials: HTTPAuthorizationCredentials = Depends(sec_auth_token), 
    db: Session = Depends(get_db)):

    x_auth_token = credentials.credentials
            
    hashed_auth_token = sec.hash_secret(x_auth_token)
    courier = db.query(dbm.Courier).filter(dbm.Courier.token_session == hashed_auth_token).first()
    
    if not courier:
        logger.warning("Proba uzycia nieprawidlowego lub nieaktywnego tokenu sesji kuriera")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Brak aktywnej sesji kuriera. Zaloguj sie ponownie"
        )

    if not courier.token_expires_at or courier.token_expires_at < datetime.now(timezone.utc).replace(tzinfo=None):
        logger.info(f"Sesja kuriera {courier.courier_login} wygasla")
        try:
            courier.token_session = None
            courier.token_expires_at = None
            db.commit()

        except Exception as e:
            db.rollback()
            logger.error(f"Blad bazy danych podczas czyszczenia wygaslej sesji kuriera {courier.courier_login}", exc_info=True)
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Krytyczny blad bazy danych podczas zapisu"
            )
        
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Brak aktywnej sesji kuriera. Zaloguj sie ponownie"
        )

    return courier

# Kurier
@router.post("/api/auth/courier-login", tags=["Kurier"], response_model=sch.CourierLoginResponse)
def courier_login(
    payload: sch.CourierLoginRequest, 
    db: Session = Depends(get_db), 
    api_key: str = Depends(sec.verify_rasp_machine_access)):

    logger.info(f"Proba logowania kuriera {payload.courier_login}")

    courier = db.query(dbm.Courier).filter(dbm.Courier.courier_login == payload.courier_login).first()

    password_to_check = courier.password_hash if courier else sec.DUMMY_HASH
    is_valid = sec.verify_password(payload.password, password_to_check)

    if not courier or not is_valid:
        logger.warning(f"Nieudane logowanie kuriera (bledny login ub haslo): {payload.courier_login}")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="ERROR: Bledny login lub haslo"
        )

    session_token, session_token_hash = sec.generate_session_token()
    expires_at = datetime.now(timezone.utc) + timedelta(minutes=15)

    try: 
        courier.token_session = session_token_hash
        courier.token_expires_at = expires_at
        db.commit()
        logger.info(f"Kurier {payload.courier_login} zalogowany pomyslnie")

    except Exception as e:
        db.rollback()
        logger.error(f"Blad bazy danych podczas zapisu sesji kuriera {payload.courier_login}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Krytyczny blad bazy danych podczas zapisu"
        )   

    return {
        "authenticated": True, 
        "token_session": session_token,
        "message": "Zalogowano pomyslnie"
        }

@router.post("/api/auth/courier-logout", tags=["Kurier"], response_model=sch.SuccessResponse)
def courier_logout(
    api_key: str = Depends(sec.verify_rasp_machine_access),
    db: Session = Depends(get_db), 
    courier: dbm.Courier = Depends(get_current_courier)):

    try:
        courier.token_session = None
        courier.token_expires_at = None
        db.commit()

    except Exception as e:
        db.rollback()
        logger.error(f"Blad bazy danych podczas wylogowywania kuriera {courier.courier_login}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Krytyczny blad bazy danych podczas zapisu"
        )   
    
    logger.info(f"Wylogowanie kuriera: {courier.courier_login}")
    return {"success": True, "message":"Wylogowano"}

@router.get("/api/machines/{machine_id}/courier/pickups", tags=["Kurier"], response_model=sch.CourierPickupsResponse)
def get_courier_pickups(
    machine_id: str,
    api_key: str = Depends(sec.verify_rasp_machine_access),
    db: Session = Depends(get_db), 
    courier: dbm.Courier = Depends(get_current_courier)):

    machine = db.query(dbm.Machine).filter(dbm.Machine.machine_id == machine_id).first()
    if not machine:
        logger.warning(f"Kurier {courier.courier_login} zapytal o nieistniejaca maszyne {machine_id}")
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, 
            detail="ERROR: Maszyna o podanym ID nie istnieje"
        )

    packages_to_pickup = db.query(dbm.Package).join(
        dbm.Locker, dbm.Locker.package_number == dbm.Package.package_number
    ).filter(
        dbm.Locker.machine_id == machine_id,
        dbm.Package.status == "AWAITING_COURIER"
    ).all()

    if not packages_to_pickup:
        logger.info(f"Kurier {courier.courier_login} sprawdzil maszyne {machine_id} - brak paczki do odbioru")
        return{
            "success": True,
            "message": "Brak paczek do odebrania w tej maszynie",
            "lockers_to_open": [],
        }

    package_numbers = [p.package_number for p in packages_to_pickup]
    lockers = db.query(dbm.Locker).filter(dbm.Locker.machine_id == machine_id, dbm.Locker.package_number.in_(package_numbers)).all()
    lockers_list = [str(l.locker_id) for l in lockers]

    logger.info(f"Kurier {courier.courier_login} pobral liste skrytek do odbioru na maszynie {machine_id}: {lockers_list}")
    
    return {
        "success": True,  
        "message":"Lista skrytek do odbioru",
        "lockers_to_open": lockers_list
    }

@router.post("/api/machines/{machine_id}/courier/confirm-pickups", tags=["Kurier"], response_model=sch.CourierPickupsResponse)
def confirm_courier_pickups(
    machine_id: str, 
    api_key: str = Depends(sec.verify_rasp_machine_access),
    db: Session = Depends(get_db), 
    courier: dbm.Courier = Depends(get_current_courier)):

    machine = db.query(dbm.Machine).filter(dbm.Machine.machine_id == machine_id).first()
    if not machine:
        logger.warning(f"Potwierdzenie odbioru odrzucone: maszyna {machine_id} nie istnieje")
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, 
            detail="ERROR: Maszyna o podanym ID nie istnieje"
        )

    packages_to_pickup = db.query(dbm.Package).join(
        dbm.Locker, dbm.Locker.package_number == dbm.Package.package_number
    ).filter(
        dbm.Locker.machine_id == machine_id,
        dbm.Package.status == "AWAITING_COURIER"
    ).all()

    if not packages_to_pickup:
        return{
            "success": True,
            "message": "Brak paczek do odebrania w tej maszynie",
            "lockers_to_open": [],
        }

    lockers_to_open = []
    picked_packages = []

    try:
        for package in packages_to_pickup:
            package.status = "ON_THE_WAY"
            package.courier_login = courier.courier_login
            picked_packages.append(package.package_number)
    
            locker = db.query(dbm.Locker).filter(
            dbm.Locker.machine_id == machine_id,
            dbm.Locker.package_number == package.package_number
            ).first()
    
            if locker:
                lockers_to_open.append(str(locker.locker_id))
                locker.status = "AVAILABLE"
                locker.package_number = None
    
        db.commit()
        logger.info(f"Kurier {courier.courier_login} odebral paczki {picked_packages} z maszyny {machine_id}"
                    f"-> otwarte skrytki: {lockers_to_open}")

    except Exception as e:
        db.rollback()
        logger.error(f"Blad bazy danych podczas potwierdzania odbioru paczek z maszyny {machine_id}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Krytyczny blad bazy danych podczas zapisu"
        )

    return {
        "success": True,  
        "message":"Odbior zatwierdzony, otwieram skrytki",
        "lockers_to_open": lockers_to_open
    }

@router.post("/api/machines/{machine_id}/courier/deliver", tags=["Kurier"], response_model=sch.CourierDeliveryResponse)
def courier_deliver(
    machine_id: str, 
    payload: sch.CourierDeliverRequest,
    api_key: str = Depends(sec.verify_rasp_machine_access), 
    db: Session = Depends(get_db), 
    courier: dbm.Courier = Depends(get_current_courier)):

    machine = db.query(dbm.Machine).filter(dbm.Machine.machine_id == machine_id).first()
    if not machine:
        logger.warning(f"Dostawa odrzucona: maszyna {machine_id} nie istnieje")
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, 
            detail="ERROR: Maszyna o podanym ID nie istnieje"
        )

    package = db.query(dbm.Package).filter(
        dbm.Package.package_number == payload.package_number,
        dbm.Package.courier_login == courier.courier_login
    ).first()

    if not package:
        logger.warning(f"Kurier {courier.courier_login} probowal dostarczyc nieistniejaca lub nieprzypisana paczke {payload.package_number}")
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Paczka nie istnieje lub jest przypisana do innego kuriera"
        )
    
    if package.status != "ON_THE_WAY":
        logger.warning(f"Kurier {courier.courier_login} probowal dostarczyc paczke {payload.package_number} o blednym statusie {package.status}")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Ta paczka nie ma statusu 'W drodze'. Nie mozna jej dostarczyc"
        )

    if package.target_machine_id != machine_id:
        logger.warning(f"Kurier {courier.courier_login} probowal dostarczyc paczke {payload.package_number} do blednej maszyny docelowej"
                       f"-> maszyna docelowa: {package.target_machine_id}, kurier przy maszynie: {machine_id}")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="To nie jest docelowa maszyna tej paczki. Nie mozna jej dostarczyc"
        )

    free_locker = db.query(dbm.Locker).filter(
        dbm.Locker.machine_id == machine_id,
        dbm.Locker.status == "AVAILABLE"
    ).with_for_update().first()

    if not free_locker:
        logger.warning(f"Brak wolnych skrytek w maszynie {machine_id} podczas dostawy paczki {payload.package_number}")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Brak wolnych skrytek w tej maszynie"
        )

    pin_code, pin_code_hash = sec.generate_pin_code()

    try:
        package.status = "AWAITING_RECIPIENT"
        package.courier_login = None

        free_locker.status = "OCCUPIED"
        free_locker.package_number = package.package_number
        free_locker.pin_code = pin_code_hash

        db.commit()

    except Exception as e:
        db.rollback()
        logger.error(f"Blad bazy danych podczas dostawy paczki {payload.package_number} do maszyny {machine_id}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Krytyczny blad bazy danych podczas zapisu"
        )

    logger.info(f"Kurier {courier.courier_login} umiescil paczke {package.package_number} w skrytce {free_locker.locker_id} na maszynie {machine_id}")

    # KOMENTARZ DO PROJEKTU 
    # W KOMERCYJNEJ WERSJI SYSTEMU W TYM MIEJSCU NASTAPILOBY WYWOLANIE API ZEWNETRZNEGO OPERATORA BRAMKI SMS
    logger.info(f"[PROJEKT - POWIADOMIENIE SMS] Do: {package.recipient_phone} | Paczka nr: {package.package_number}"
                f" Wygenerowany kod PIN do odbioru: {pin_code} | Adres skrytki pocztowej: {machine.address}")


    return {
        "success": True, 
        "message": "Paczka zarejestrowana, otwieram skrytke", 
        "locker_id": free_locker.locker_id
    }

