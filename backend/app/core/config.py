import os
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parents[2]
ENV_PATH = BASE_DIR / ".env"

load_dotenv(ENV_PATH, override=True)

AWS_PROFILE = os.getenv("AWS_PROFILE")
AWS_REGION = os.getenv("AWS_REGION")
S3_BUCKET_NAME = os.getenv("S3_BUCKET_NAME")

S3_RAW_PREFIX = os.getenv(
    "S3_RAW_PREFIX",
    "raw/"
)

S3_SOURCE_CONFIG_PREFIX = os.getenv(
    "S3_SOURCE_CONFIG_PREFIX",
    "metadata/source_configs/"
)

S3_TARGET_CONFIG_PREFIX = os.getenv(
    "S3_TARGET_CONFIG_PREFIX",
    "metadata/target_configs/"
)

S3_MAPPING_CONFIG_PREFIX = os.getenv(
    "S3_MAPPING_CONFIG_PREFIX",
    "metadata/mapping_configs/"
)
