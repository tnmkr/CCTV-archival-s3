from fastapi import FastAPI, HTTPException, UploadFile, File
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from pydantic import BaseModel
from typing import List, Optional
import os
import boto3
from boto3.dynamodb.conditions import Key, Attr
from botocore.exceptions import ClientError
from datetime import datetime
from dotenv import load_dotenv
import uuid
import json

# Load environment variables
load_dotenv()

app = FastAPI(title="CCTV Archival Dashboard")

# Cache configuration
CACHE_FILE = "cache/videos_cache.json"

# AWS Configuration
AWS_REGION = "ap-south-1"
S3_BUCKET_NAME = "cctv-footage-tnmkr"
DYNAMODB_TABLE_NAME = "CCTV_Video_Index"
PRESIGNED_URL_EXPIRATION = 3600
USE_DYNAMODB = True

# Initialize AWS clients (credentials auto-detected from environment variables)
s3_client = boto3.client('s3', region_name=AWS_REGION)

# Only initialize DynamoDB if enabled
if USE_DYNAMODB:
    dynamodb = boto3.resource('dynamodb', region_name=AWS_REGION)
    table = dynamodb.Table(DYNAMODB_TABLE_NAME)
else:
    dynamodb = None
    table = None

# CORS middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Mount static files directory
if os.path.exists("static"):
    app.mount("/static", StaticFiles(directory="static"), name="static")


# Models
class VideoFile(BaseModel):
    video_id: str
    camera_location: str
    timestamp: str
    s3_object_key: str
    s3_bucket: str
    file_size_bytes: int
    status: Optional[str] = "active"  # "active" or "archived"


class PresignedUrlRequest(BaseModel):
    filename: str
    camera_location: Optional[str] = "Unknown"


# Helper functions
def read_cache():
    """Read cached video data from file"""
    try:
        if os.path.exists(CACHE_FILE):
            with open(CACHE_FILE, 'r') as f:
                data = json.load(f)
                print(f"📂 Loaded {len(data)} videos from cache")
                return data
        else:
            print("📂 No cache file found")
            return []
    except Exception as e:
        print(f"❌ Error reading cache: {str(e)}")
        return []


def write_cache(data):
    """Write video data to cache file"""
    try:
        # Ensure cache directory exists
        os.makedirs(os.path.dirname(CACHE_FILE), exist_ok=True)
        
        with open(CACHE_FILE, 'w') as f:
            json.dump(data, f, indent=2, default=str)
        
        print(f"💾 Cached {len(data)} videos to {CACHE_FILE}")
    except Exception as e:
        print(f"❌ Error writing cache: {str(e)}")


def get_videos_from_dynamodb(status: Optional[str] = None):
    """Fetch videos from DynamoDB"""
    if not USE_DYNAMODB or table is None:
        print("⚠️  DynamoDB is disabled, using sample data")
        return get_sample_videos(status)
    
    try:
        print(f"📊 Fetching videos from DynamoDB table: {DYNAMODB_TABLE_NAME}")
        if status:
            print(f"   Filtering by status: {status}")
            response = table.scan(
                FilterExpression=Attr('status').eq(status)
            )
        else:
            print("   Fetching all videos")
            response = table.scan()
        
        items = response.get('Items', [])
        print(f"✅ Found {len(items)} video(s) in DynamoDB")
        
        # Debug: Print first item schema if available
        if items:
            print(f"📋 Sample item schema: {list(items[0].keys())}")
            print(f"📋 Sample timestamp value: {items[0].get('timestamp', 'N/A')} (type: {type(items[0].get('timestamp', 'N/A')).__name__})")
        
        return items
    except ClientError as e:
        error_code = e.response['Error']['Code']
        error_msg = e.response['Error']['Message']
        print(f"❌ DynamoDB Error [{error_code}]: {error_msg}")
        print(f"   Table: {DYNAMODB_TABLE_NAME}")
        print("   Falling back to sample data")
        return get_sample_videos(status)
    except Exception as e:
        print(f"❌ Unexpected error fetching from DynamoDB: {str(e)}")
        print("   Falling back to sample data")
        return get_sample_videos(status)


def get_sample_videos(status: Optional[str] = None):
    """Fallback sample data when DynamoDB is not available"""
    sample_videos = [
        {
            "video_id": "1",
            "camera_location": "Camera 1 - Front Entrance",
            "timestamp": "2025-10-25T10:00:00",
            "s3_object_key": "camera1_2025-10-25_10-00.mp4",
            "s3_bucket": S3_BUCKET_NAME,
            "file_size_bytes": 1024000,
            "status": "active"
        },
        {
            "video_id": "2",
            "camera_location": "Camera 2 - Parking Lot",
            "timestamp": "2025-10-25T11:30:00",
            "s3_object_key": "camera2_2025-10-25_11-30.mp4",
            "s3_bucket": S3_BUCKET_NAME,
            "file_size_bytes": 2048000,
            "status": "active"
        },
        {
            "video_id": "3",
            "camera_location": "Camera 1 - Front Entrance",
            "timestamp": "2025-10-24T09:15:00",
            "s3_object_key": "camera1_2025-10-24_09-15.mp4",
            "s3_bucket": S3_BUCKET_NAME,
            "file_size_bytes": 1536000,
            "status": "archived"
        },
    ]
    if status:
        return [v for v in sample_videos if v["status"] == status]
    return sample_videos


# Test data (removed, using DynamoDB now)
# sample_videos = [...]


@app.get("/")
async def read_root():
    """Serve the main HTML page"""
    return FileResponse("static/index.html")


@app.get("/api/videos")
async def get_videos(status: Optional[str] = None, refresh: bool = False):
    """Get all videos or filter by status. Use refresh=true to fetch from DynamoDB and update cache."""
    if refresh:
        # Fetch fresh data from DynamoDB and update cache
        print("🔄 Refresh requested - fetching from DynamoDB")
        videos = get_videos_from_dynamodb(status)
        
        # If we got data from DynamoDB (not sample data), cache it
        if videos and USE_DYNAMODB:
            # Get all videos without status filter for caching
            all_videos = get_videos_from_dynamodb(None) if status else videos
            write_cache(all_videos)
        
        return videos
    else:
        # Use cached data for normal requests
        print("📂 Using cached data")
        cached_videos = read_cache()
        
        # If cache is empty, fall back to DynamoDB
        if not cached_videos:
            print("⚠️  Cache empty, fetching from DynamoDB")
            cached_videos = get_videos_from_dynamodb(None)
            if cached_videos:
                write_cache(cached_videos)
        
        # Filter by status if requested
        if status:
            return [v for v in cached_videos if v.get('status') == status]
        
        return cached_videos


@app.get("/api/videos/{video_id}")
async def get_video(video_id: str):
    """Get a specific video by ID"""
    if not USE_DYNAMODB or table is None:
        print(f"⚠️  DynamoDB disabled, fetching video {video_id} from sample data")
        videos = get_sample_videos()
        video = next((v for v in videos if v["video_id"] == video_id), None)
        if not video:
            raise HTTPException(status_code=404, detail="Video not found")
        return video
    
    try:
        print(f"🔍 Fetching video with ID: {video_id}")
        response = table.get_item(Key={'video_id': video_id})
        video = response.get('Item')
        if not video:
            print(f"❌ Video {video_id} not found in DynamoDB")
            raise HTTPException(status_code=404, detail="Video not found")
        print(f"✅ Found video: {video.get('s3_object_key', 'unknown')}")
        return video
    except ClientError as e:
        print(f"❌ DynamoDB Error getting video {video_id}: {e}")
        raise HTTPException(status_code=404, detail="Video not found")


@app.post("/api/videos/{video_id}/unarchive")
async def unarchive_video(video_id: str):
    """Unarchive a video"""
    if not USE_DYNAMODB or table is None:
        print(f"⚠️  DynamoDB disabled, cannot unarchive video {video_id}")
        raise HTTPException(status_code=501, detail="DynamoDB not configured")
    
    try:
        print(f"📤 Unarchiving video: {video_id}")
        table.update_item(
            Key={'video_id': video_id},
            UpdateExpression='SET #status = :status',
            ExpressionAttributeNames={'#status': 'status'},
            ExpressionAttributeValues={':status': 'active'}
        )
        video = await get_video(video_id)
        print(f"✅ Video unarchived successfully: {video.get('s3_object_key', 'unknown')}")
        return {"message": "Video unarchived successfully", "video": video}
    except ClientError as e:
        print(f"❌ Error unarchiving video {video_id}: {e}")
        raise HTTPException(status_code=404, detail="Video not found")


@app.delete("/api/videos/{video_id}")
async def delete_video(video_id: str):
    """Delete a video"""
    if not USE_DYNAMODB or table is None:
        print(f"⚠️  DynamoDB disabled, cannot delete video {video_id}")
        raise HTTPException(status_code=501, detail="DynamoDB not configured")
    
    try:
        # Get video info first to delete from S3
        video = await get_video(video_id)
        
        print(f"🗑️  Deleting video: {video.get('s3_object_key', 'unknown')}")
        
        # Delete from S3
        if video.get('s3_object_key'):
            try:
                print(f"   Deleting from S3: {video['s3_object_key']}")
                s3_client.delete_object(Bucket=S3_BUCKET_NAME, Key=video['s3_object_key'])
                print("   ✅ Deleted from S3")
            except ClientError as e:
                print(f"   ⚠️  Error deleting from S3: {e}")
        
        # Delete from DynamoDB
        print(f"   Deleting from DynamoDB: {video_id}")
        table.delete_item(Key={'video_id': video_id})
        print("✅ Video deleted successfully")
        
        # Update cache - remove the deleted video
        try:
            cached_videos = read_cache()
            updated_cache = [v for v in cached_videos if v.get('video_id') != video_id]
            if len(updated_cache) < len(cached_videos):
                write_cache(updated_cache)
                print(f"💾 Removed video {video_id} from cache")
        except Exception as e:
            print(f"⚠️  Error updating cache: {str(e)}")
        
        return {"message": "Video deleted successfully"}
    except ClientError as e:
        print(f"❌ Error deleting video {video_id}: {e}")
        raise HTTPException(status_code=404, detail="Video not found")


@app.post("/api/videos/presigned-url")
async def get_presigned_url(request: PresignedUrlRequest):
    """Generate a presigned URL for direct S3 upload (does not modify DynamoDB)"""
    try:
        # Validate file type
        if not request.filename.lower().endswith('.mp4'):
            raise HTTPException(status_code=400, detail="Only MP4 files are allowed")
        
        # Use original filename without modification
        s3_object_key = request.filename
        
        print(f"🔗 Generating presigned URL for: {request.filename}")
        print(f"   S3 Object Key: {s3_object_key}")
        
        # Generate presigned URL for PUT operation
        presigned_url = s3_client.generate_presigned_url(
            'put_object',
            Params={
                'Bucket': S3_BUCKET_NAME,
                'Key': s3_object_key,
                'ContentType': 'video/mp4'
            },
            ExpiresIn=PRESIGNED_URL_EXPIRATION
        )
        
        print("   ✅ Presigned URL generated (DynamoDB will be updated externally)")
        
        return {
            "presigned_url": presigned_url,
            "s3_object_key": s3_object_key
        }
        
    except Exception as e:
        print(f"❌ Error generating presigned URL: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Failed to generate presigned URL: {str(e)}")


@app.get("/api/videos/{video_id}/download-url")
async def get_download_url(video_id: str):
    """Generate a presigned URL for downloading a video from S3"""
    try:
        # Get video details from DynamoDB
        video = await get_video(video_id)
        
        s3_object_key = video.get('s3_object_key')
        if not s3_object_key:
            raise HTTPException(status_code=404, detail="S3 object key not found for this video")
        
        print(f"⬇️  Generating download URL for: {s3_object_key}")
        
        # Generate presigned URL for GET operation with content-disposition to force download
        presigned_url = s3_client.generate_presigned_url(
            'get_object',
            Params={
                'Bucket': S3_BUCKET_NAME,
                'Key': s3_object_key,
                'ResponseContentDisposition': f'attachment; filename="{s3_object_key}"'
            },
            ExpiresIn=PRESIGNED_URL_EXPIRATION
        )
        
        print(f"   ✅ Download URL generated (expires in {PRESIGNED_URL_EXPIRATION}s)")
        
        return {
            "download_url": presigned_url,
            "filename": s3_object_key
        }
        
    except HTTPException:
        raise
    except Exception as e:
        print(f"❌ Error generating download URL: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Failed to generate download URL: {str(e)}")


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000, reload=True)
