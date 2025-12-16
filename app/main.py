import json
import os
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, List

from fastapi import FastAPI, HTTPException, Depends, Body
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session
import jwt

from app.database import get_db, DriverLicense, VehicleRegistration
from app.extractor import extract_and_store_abbyy_response

# ============================================================================
# CONFIGURATION
# ============================================================================

MOCK_DATA_DIR = "mock_abbyy_responses"

# JWT Configuration
SECRET_KEY = "your-secret-key-change-in-production"  # CHANGE THIS!
ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = 60

# Hardcoded user for login
VALID_USERNAME = "admin"
VALID_PASSWORD = "admin123"  # CHANGE THIS!

# Create mock data directory if it doesn't exist
Path(MOCK_DATA_DIR).mkdir(parents=True, exist_ok=True)

# Security scheme
security = HTTPBearer()


# ============================================================================
# PYDANTIC MODELS
# ============================================================================

class LoginRequest(BaseModel):
    """Login request model"""
    username: str = Field(..., description="Username")
    password: str = Field(..., description="Password")


class TokenResponse(BaseModel):
    """JWT token response"""
    access_token: str = Field(..., description="JWT access token")
    token_type: str = Field(default="bearer", description="Token type")
    expires_in: int = Field(..., description="Token expiration time in minutes")


class UploadResponse(BaseModel):
    """Upload response model"""
    status: str = Field(..., description="Response status")
    message: str = Field(..., description="Response message")
    file_path: str = Field(..., description="File path where JSON was saved")
    extracted: dict = Field(default_factory=dict, description="Extracted data summary")


class ListResponseModel(BaseModel):
    """Response model for listing files"""
    status: str
    count: int
    files: list


class HealthCheckModel(BaseModel):
    """Response model for health check"""
    status: str
    service: str


class DriverLicenseResponse(BaseModel):
    """Driver License response model"""
    id: int
    tn_dl: str
    first_first_name: str
    first_last_name: str
    date_issued: datetime
    expiration_date: datetime
    agency: str
    batch_id: str
    created_at: datetime
    
    class Config:
        from_attributes = True


class VehicleRegistrationResponse(BaseModel):
    """Vehicle Registration response model"""
    id: int
    vin: str
    license_plate: str
    make: str
    year_model: str
    registered_owner: str
    date_issued: datetime
    expiration_date: datetime
    batch_id: str
    created_at: datetime
    
    class Config:
        from_attributes = True


# ============================================================================
# JWT AUTHENTICATION
# ============================================================================

def create_access_token(data: dict, expires_delta: timedelta = None) -> str:
    """
    Create a JWT access token
    
    Args:
        data: Data to encode in token
        expires_delta: Token expiration time
        
    Returns:
        Encoded JWT token
    """
    to_encode = data.copy()
    
    if expires_delta:
        expire = datetime.utcnow() + expires_delta
    else:
        expire = datetime.utcnow() + timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    
    to_encode.update({"exp": expire})
    encoded_jwt = jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)
    
    return encoded_jwt


def verify_token(credentials: HTTPAuthorizationCredentials = Depends(security)) -> str:
    """
    Verify JWT token from Authorization header
    
    Args:
        credentials: HTTP bearer credentials
        
    Returns:
        Username if token is valid
        
    Raises:
        HTTPException: If token is invalid or expired
    """
    token = credentials.credentials
    
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        username: str = payload.get("sub")
        
        if username is None:
            raise HTTPException(
                status_code=401,
                detail="Invalid token: no username"
            )
        
        return username
    
    except jwt.ExpiredSignatureError:
        raise HTTPException(
            status_code=401,
            detail="Token has expired"
        )
    except jwt.InvalidTokenError:
        raise HTTPException(
            status_code=401,
            detail="Invalid token"
        )
    except Exception as e:
        raise HTTPException(
            status_code=401,
            detail=f"Token validation failed: {str(e)}"
        )


# ============================================================================
# FASTAPI APP
# ============================================================================

app = FastAPI(
    title="ABBYY Mock OCR Service",
    description="Mock ABBYY OCR service with database extraction. "
                "Post JSON, we save it and extract fields to database.",
    version="2.0.0",
    docs_url="/docs",
    redoc_url="/redoc",
    openapi_url="/openapi.json"
)


# ============================================================================
# ENDPOINTS
# ============================================================================

@app.get(
    "/health",
    response_model=HealthCheckModel,
    tags=["Health"],
    summary="Health Check"
)
async def health_check() -> HealthCheckModel:
    """Health check endpoint - no authentication required"""
    return HealthCheckModel(
        status="healthy",
        service="ABBYY Mock OCR Service"
    )


@app.post(
    "/login",
    response_model=TokenResponse,
    tags=["Authentication"],
    summary="Login & Get JWT Token"
)
async def login(request: LoginRequest) -> TokenResponse:
    """
    Login with username/password to get JWT access token.
    
    Default credentials:
    - username: admin
    - password: admin123
    """
    if request.username != VALID_USERNAME or request.password != VALID_PASSWORD:
        raise HTTPException(
            status_code=401,
            detail="Invalid username or password"
        )
    
    access_token_expires = timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    access_token = create_access_token(
        data={"sub": request.username},
        expires_delta=access_token_expires
    )
    
    return TokenResponse(
        access_token=access_token,
        token_type="bearer",
        expires_in=ACCESS_TOKEN_EXPIRE_MINUTES
    )


@app.post(
    "/upload",
    response_model=UploadResponse,
    tags=["Upload"],
    summary="Upload OCR Response & Extract Fields"
)
async def upload(
    json_payload: dict = Body(..., example={"BatchId": 203444, "Documents": []}),
    username: str = Depends(verify_token),
    db: Session = Depends(get_db)
) -> UploadResponse:
    """
    Upload ABBYY OCR response JSON.
    - Saves it as .json file
    - Extracts fields to database
    - Returns extraction summary
    
    Requires JWT authentication (Bearer token).
    """
    try:
        # Save JSON file
        timestamp = datetime.utcnow().strftime("%Y%m%d_%H%M%S")
        batch_id = json_payload.get("BatchId", f"batch_{uuid.uuid4().hex[:8]}")
        filename = f"{batch_id}_{timestamp}.json"
        filepath = os.path.join(MOCK_DATA_DIR, filename)
        
        with open(filepath, "w", encoding="utf-8") as f:
            json.dump(json_payload, f, indent=2, ensure_ascii=False)
        
        # Extract and store data
        extracted = extract_and_store_abbyy_response(db, batch_id, json_payload)
        
        return UploadResponse(
            status="success",
            message=f"JSON saved to {filename} & fields extracted to database",
            file_path=filepath,
            extracted=extracted
        )
    
    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail=f"Error: {str(e)}"
        )


@app.get(
    "/list",
    response_model=ListResponseModel,
    tags=["Retrieve"],
    summary="List All Saved JSON Files"
)
async def list_files(
    username: str = Depends(verify_token)
) -> ListResponseModel:
    """List all saved ABBYY OCR response files"""
    try:
        files = os.listdir(MOCK_DATA_DIR)
        json_files = [f for f in files if f.endswith(".json")]
        
        return ListResponseModel(
            status="success",
            count=len(json_files),
            files=sorted(json_files, reverse=True)
        )
    
    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail=f"Error listing files: {str(e)}"
        )


# ============================================================================
# DATABASE QUERY ENDPOINTS
# ============================================================================

@app.get(
    "/driver-licenses",
    response_model=List[DriverLicenseResponse],
    tags=["Query"],
    summary="Get All Driver Licenses"
)
async def get_driver_licenses(
    username: str = Depends(verify_token),
    db: Session = Depends(get_db)
) -> List[DriverLicenseResponse]:
    """Get all extracted driver licenses from database"""
    try:
        licenses = db.query(DriverLicense).all()
        return licenses
    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail=f"Error fetching driver licenses: {str(e)}"
        )


@app.get(
    "/driver-licenses/{license_id}",
    response_model=DriverLicenseResponse,
    tags=["Query"],
    summary="Get Driver License by ID"
)
async def get_driver_license(
    license_id: int,
    username: str = Depends(verify_token),
    db: Session = Depends(get_db)
) -> DriverLicenseResponse:
    """Get specific driver license by ID"""
    try:
        license = db.query(DriverLicense).filter(DriverLicense.id == license_id).first()
        if not license:
            raise HTTPException(status_code=404, detail="Driver license not found")
        return license
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error: {str(e)}")


@app.get(
    "/vehicles",
    response_model=List[VehicleRegistrationResponse],
    tags=["Query"],
    summary="Get All Vehicles"
)
async def get_vehicles(
    username: str = Depends(verify_token),
    db: Session = Depends(get_db)
) -> List[VehicleRegistrationResponse]:
    """Get all extracted vehicle registrations from database"""
    try:
        vehicles = db.query(VehicleRegistration).all()
        return vehicles
    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail=f"Error fetching vehicles: {str(e)}"
        )


@app.get(
    "/vehicles/{vehicle_id}",
    response_model=VehicleRegistrationResponse,
    tags=["Query"],
    summary="Get Vehicle by ID"
)
async def get_vehicle(
    vehicle_id: int,
    username: str = Depends(verify_token),
    db: Session = Depends(get_db)
) -> VehicleRegistrationResponse:
    """Get specific vehicle registration by ID"""
    try:
        vehicle = db.query(VehicleRegistration).filter(VehicleRegistration.id == vehicle_id).first()
        if not vehicle:
            raise HTTPException(status_code=404, detail="Vehicle not found")
        return vehicle
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error: {str(e)}")


@app.get(
    "/vehicles/vin/{vin}",
    response_model=VehicleRegistrationResponse,
    tags=["Query"],
    summary="Search Vehicle by VIN"
)
async def get_vehicle_by_vin(
    vin: str,
    username: str = Depends(verify_token),
    db: Session = Depends(get_db)
) -> VehicleRegistrationResponse:
    """Search vehicle by VIN"""
    try:
        vehicle = db.query(VehicleRegistration).filter(VehicleRegistration.vin == vin).first()
        if not vehicle:
            raise HTTPException(status_code=404, detail=f"Vehicle with VIN {vin} not found")
        return vehicle
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error: {str(e)}")


# ============================================================================
# ENTRY POINT
# ============================================================================

if __name__ == "__main__":
    import uvicorn
    
    uvicorn.run(
        app,
        host="0.0.0.0",
        port=8000,
        log_level="info"
    )