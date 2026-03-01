import logging
from typing import Optional

from fastapi import APIRouter, HTTPException, Query, Request, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from app.constants import UserRole
from app.dependencies import get_supabase, require_role

router = APIRouter(
    prefix="/api/chatrooms",
    tags=["chatrooms"],
)

logger = logging.getLogger(__name__)


class CreateChatroomRequest(BaseModel):
    name: str
    chatroom_type: str = "TEAM"
    supervisor_id: Optional[str] = None


class EditChatroomRequest(BaseModel):
    name: str


class AssignSupervisorRequest(BaseModel):
    supervisor_id: str


@router.get("")
async def get_chatrooms(
    request: Request,
    chatroom_type: Optional[str] = Query(None)
) -> JSONResponse:
    """Retrieves the chatrooms for a specific user, optionally filtered by type."""
    try:
        user_id = request.state.user_id
        supabase = get_supabase()

        response = supabase.rpc("get_user_chatrooms_ordered", {"p_user_id": user_id}).execute()

        if response.data is None:
            response.data = []

        # TODO: type filter only works after get_user_chatrooms_ordered.sql is updated to return chatroom_type and team_id
        data = response.data
        if chatroom_type is not None:
            data = [c for c in data if c.get("chatroom_type") == chatroom_type]

        logger.debug(f"GET - {router.prefix}\nFound {len(data)} chatroom{'s' if len(data) != 1 else ''} for user {user_id}")

        return JSONResponse(
            status_code=status.HTTP_200_OK,
            content=data
        )
    except Exception as e:
        logger.error(f"GET - {router.prefix}\nError fetching chatrooms: {str(e)}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=e.detail if hasattr(e, 'detail') else str(e)
        )


@router.get("/{chatroom_id}")
async def get_chatroom(chatroom_id: str) -> JSONResponse:
    """Retrieves a specific chatroom."""
    try:
        supabase = get_supabase()

        response = (
            supabase.table("chatrooms")
            .select("chatroom_id, name, creator_id, chatroom_type, team_id")
            .eq("chatroom_id", chatroom_id)
            .single()
            .execute()
        )

        if response.data is None:
            logger.warning(f"GET - {router.prefix}/{chatroom_id}\nChatroom not found")
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Chatroom not found"
            )

        logger.debug(f"GET - {router.prefix}/{chatroom_id}\nFound chatroom: {response.data['name']}")

        return JSONResponse(
            status_code=status.HTTP_200_OK,
            content=response.data
        )
    except Exception as e:
        logger.error(f"GET - {router.prefix}/{chatroom_id}\nError fetching chatroom: {str(e)}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=e.detail if hasattr(e, 'detail') else str(e)
        )


@router.post("")
async def create_chatroom(request: Request, body: CreateChatroomRequest) -> JSONResponse:
    """Creates a new chatroom."""
    try:
        user_id = request.state.user_id
        role = request.state.role
        supabase = get_supabase()

        # GLOBAL_BROADCAST is seeded — not user-creatable via API
        if body.chatroom_type == "GLOBAL_BROADCAST":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="GLOBAL_BROADCAST chatrooms cannot be created via this endpoint"
            )

        # Only coordinator and supervisor can create TEAM chatrooms
        if body.chatroom_type == "TEAM" and role == UserRole.STUDENT:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Students cannot create team chatrooms"
            )

        # supervisor_id is required for TEAM chatrooms
        if body.chatroom_type == "TEAM" and not body.supervisor_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="supervisor_id is required when creating a TEAM chatroom"
            )

        team_id = None
        if body.chatroom_type == "TEAM":
            # Insert teams row first — team name matches chatroom name
            team_response = (
                supabase.table("teams")
                .insert({
                    "name": body.name,
                    "supervisor_id": body.supervisor_id
                })
                .execute()
            )

            if not team_response.data:
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail="Failed to create team"
                )

            team_id = team_response.data[0]["team_id"]

        # Insert chatroom
        chatroom_insert = {
            "creator_id": user_id,
            "name": body.name,
            "chatroom_type": body.chatroom_type,
        }
        if team_id:
            chatroom_insert["team_id"] = team_id

        chatroom_response = (
            supabase.table("chatrooms")
            .insert(chatroom_insert)
            .execute()
        )

        if not chatroom_response.data:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Failed to create chatroom"
            )

        chatroom_id = chatroom_response.data[0]["chatroom_id"]

        # Add creator as owner
        supabase.table("members").insert({
            "chatroom_id": chatroom_id,
            "user_id": user_id,
            "role_in_room": "owner"
        }).execute()

        # Auto-add supervisor as member for TEAM chatrooms (if supervisor is not the creator)
        if body.chatroom_type == "TEAM" and body.supervisor_id != user_id:
            supabase.table("members").insert({
                "chatroom_id": chatroom_id,
                "user_id": body.supervisor_id,
                "role_in_room": "member"
            }).execute()

        logger.debug(f"POST - {router.prefix}\nUser {user_id} created {body.chatroom_type} chatroom: {body.name}")

        return JSONResponse(
            status_code=status.HTTP_201_CREATED,
            content={"chatroom_id": chatroom_id}
        )
    except Exception as e:
        logger.error(f"POST - {router.prefix}/\nError creating chatroom: {str(e)}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=e.detail if hasattr(e, 'detail') else str(e)
        )


@router.put("/{chatroom_id}")
async def edit_chatroom(chatroom_id: str, body: EditChatroomRequest) -> JSONResponse:
    """Edits an existing chatroom."""
    try:
        supabase = get_supabase()

        response = (
            supabase.table("chatrooms")
            .update({"name": body.name})
            .eq("chatroom_id", chatroom_id)
            .execute()
        )

        if response.data is None or len(response.data) == 0:
            logger.warning(f"PUT - {router.prefix}/{chatroom_id}\nChatroom not found for update")
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Chatroom not found"
            )

        logger.debug(f"PUT - {router.prefix}/{chatroom_id}\nUpdated chatroom name to: {body.name}")

        return JSONResponse(
            status_code=status.HTTP_200_OK,
            content={
                "message": "Chatroom updated successfully",
                "chatroom_id": chatroom_id,
                "new_name": body.name
            }
        )
    except Exception as e:
        logger.error(f"PUT - {router.prefix}/{chatroom_id}\nError updating chatroom: {str(e)}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=e.detail if hasattr(e, 'detail') else str(e)
        )


@router.delete("/{chatroom_id}")
async def delete_chatroom(chatroom_id: str) -> JSONResponse:
    """Deletes a chatroom."""
    try:
        supabase = get_supabase()

        # Clean up remaining document files in the chatroom (raw files)
        documents_response = (
            supabase.table("documents")
            .select("document_id")
            .eq("chatroom_id", chatroom_id)
            .execute()
        )

        documents_paths = [f"{chatroom_id}/{doc['document_id']}" for doc in documents_response.data]
        documents_paths.append(chatroom_id)  # Delete chatroom folder from storage
        (
            supabase.storage
            .from_("knowledge-bases")
            .remove(documents_paths)
        )

        # Clean up remaining attachment files in the chatroom (raw files)
        attachments_response = supabase.rpc("get_chatroom_attachments", {"p_chatroom_id": chatroom_id}).execute()

        if attachments_response.data:
            attachments_paths = [f"{chatroom_id}/{att['attachment_id']}" for att in attachments_response.data]
            attachments_paths.append(chatroom_id)  # Delete chatroom folder from storage
            (
                supabase.storage
                .from_("attachments")
                .remove(attachments_paths)
            )

        # Delete the chatroom entry in DB
        # Deletion of other associated data such as messages, invites, and document entries are cascaded
        (
            supabase.table("chatrooms")
            .delete()
            .eq("chatroom_id", chatroom_id)
            .execute()
        )

        return JSONResponse(
            status_code=status.HTTP_200_OK,
            content={
                "message": "Chatroom deleted successfully",
                "old_chatroom_id": chatroom_id
            }
        )

    except Exception as e:
        logger.error(f"DELETE - {router.prefix}/{chatroom_id}\nError deleting chatroom: {str(e)}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=e.detail if hasattr(e, 'detail') else str(e)
        )


@router.delete("/{chatroom_id}/user/{user_id}")
async def remove_member(chatroom_id: str, user_id: str) -> JSONResponse:
    """Removes a user from a chatroom (i.e., leaving the chatroom)."""
    try:
        supabase = get_supabase()

        # Delete user from chatroom members
        response = (
            supabase.table("members")
            .delete()
            .eq("chatroom_id", chatroom_id)
            .eq("user_id", user_id)
            .execute()
        )

        if response.data is None or len(response.data) == 0:
            logger.warning(f"DELETE - {router.prefix}/{chatroom_id}/user/{user_id}\nUser not found")
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="User not found"
            )

        logger.debug(f"DELETE - {router.prefix}/{chatroom_id}/user/{user_id}\nRemoved user {user_id} from chatroom {chatroom_id}")

        return JSONResponse(
            status_code=status.HTTP_200_OK,
            content={"message": "User removed successfully"}
        )
    except Exception as e:
        logger.error(f"DELETE - {router.prefix}/{chatroom_id}/user/{user_id}\nError removing member: {str(e)}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=e.detail if hasattr(e, 'detail') else str(e)
        )


@router.post("/{chatroom_id}/assign-supervisor", dependencies=[require_role(UserRole.COORDINATOR)])
async def assign_supervisor(chatroom_id: str, body: AssignSupervisorRequest) -> JSONResponse:
    """Assigns or reassigns a supervisor to a TEAM chatroom (coordinator only)."""
    try:
        supabase = get_supabase()

        # Fetch chatroom to verify it is a TEAM type with a linked team
        chatroom_response = (
            supabase.table("chatrooms")
            .select("chatroom_type, team_id")
            .eq("chatroom_id", chatroom_id)
            .single()
            .execute()
        )

        if not chatroom_response.data:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Chatroom not found"
            )

        chatroom = chatroom_response.data
        if chatroom["chatroom_type"] != "TEAM" or not chatroom["team_id"]:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Supervisor can only be assigned to TEAM chatrooms"
            )

        # Verify the new supervisor exists and has the supervisor role
        supervisor_response = (
            supabase.table("users")
            .select("user_id, role")
            .eq("user_id", body.supervisor_id)
            .single()
            .execute()
        )

        if not supervisor_response.data:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Supervisor user not found"
            )

        if supervisor_response.data["role"] != UserRole.SUPERVISOR:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Assigned user must have the supervisor role"
            )

        # Update teams.supervisor_id
        supabase.table("teams").update({
            "supervisor_id": body.supervisor_id
        }).eq("team_id", chatroom["team_id"]).execute()

        logger.debug(f"POST - {router.prefix}/{chatroom_id}/assign-supervisor\nAssigned supervisor {body.supervisor_id} to team {chatroom['team_id']}")

        return JSONResponse(
            status_code=status.HTTP_200_OK,
            content={
                "message": "Supervisor assigned successfully",
                "chatroom_id": chatroom_id,
                "supervisor_id": body.supervisor_id
            }
        )
    except Exception as e:
        logger.error(f"POST - {router.prefix}/{chatroom_id}/assign-supervisor\nError assigning supervisor: {str(e)}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=e.detail if hasattr(e, 'detail') else str(e)
        )
