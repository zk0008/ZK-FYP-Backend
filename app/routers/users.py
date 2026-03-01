import logging

from fastapi import APIRouter, HTTPException, Request, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from app.constants import UserRole
from app.dependencies import get_supabase, require_role

router = APIRouter(
    prefix="/api/users",
    tags=["users"],
)

logger = logging.getLogger(__name__)


@router.get("/me")
async def get_me(request: Request) -> JSONResponse:
    """Returns the current user's ID, username, and role."""
    return JSONResponse(
        status_code=status.HTTP_200_OK,
        content={
            "user_id":  request.state.user_id,
            "username": request.state.username,
            "role":     request.state.role,
        }
    )


class AssignRoleRequest(BaseModel):
    target_user_id: str
    role: UserRole


@router.patch("/role", dependencies=[require_role(UserRole.COORDINATOR)])
async def assign_role(body: AssignRoleRequest) -> JSONResponse:
    """Assigns a role to a user. Coordinator only."""
    supabase = get_supabase()

    response = (
        supabase.table("users")
        .update({"role": body.role})
        .eq("user_id", body.target_user_id)
        .execute()
    )

    if not response.data:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found"
        )

    logger.debug(f"PATCH - {router.prefix}/role\nAssigned role '{body.role}' to user {body.target_user_id}")

    return JSONResponse(
        status_code=status.HTTP_200_OK,
        content={"message": f"Role updated to '{body.role}'"}
    )


@router.delete("/{user_id}")
async def delete_user(user_id: str) -> JSONResponse:
    """
    Deletes a user and all their associated data, including:
    - All chatrooms owned by the user
    - All documents uploaded in those chatrooms
    - All messages in those chatrooms (handled by cascading deletes)
    - All invites to those chatrooms (handled by cascading deletes)
    - The user entry in the Supabase public.users table
    - The user entry in Supabase auth.users table

    Args:
        user_id (str): The ID of the user to delete.
 
    Returns:
        JSONResponse: A response indicating success or failure of the deletion.
    """
    supabase = get_supabase()

    try:
        logger.debug(f"DELETE - {router.prefix}/users\nReceived request to delete user {user_id}")

        # Delete all document files from bucket in all chatrooms owned by the user
        documents_response = (
            supabase.rpc("get_documents_in_chatrooms_owned_by_user", {"p_user_id": user_id})
            .execute()
        )

        documents_paths = [
            f"{doc['chatroom_id']}/{doc['document_id']}" for doc in documents_response.data
        ] + [
            f"{doc['chatroom_id']}" for doc in documents_response.data
        ]
        if len(documents_paths) > 0:
            (
                supabase.storage
                .from_("knowledge-bases")
                .remove(documents_paths)
            )

        # Delete all attachment files from bucket in all chatrooms owned by the user
        attachments_response = (
            supabase.rpc("get_attachments_in_chatrooms_owned_by_user", {"p_user_id": user_id})
            .execute()
        )
        attachments_paths = [
            f"{att['chatroom_id']}/{att['filename']}" for att in attachments_response.data
        ] + [
            f"{att['chatroom_id']}" for att in attachments_response.data
        ]
        if len(attachments_paths) > 0:
            (
                supabase.storage
                .from_("attachments")
                .remove(attachments_paths)
            )

        # Delete all chatrooms owned by the user
        (
            supabase.table("chatrooms")
            .delete()
            .eq("creator_id", user_id)
            .execute()
        )

        # Delete user from Supabase public.users table
        delete_user_response = (
            supabase.table("users")
            .delete()
            .eq("user_id", user_id)
            .execute()
        )

        # Delete user from Supabase using supabase.auth.admin.delete_user()
        auth_id = delete_user_response.data[0].get("auth_id")
        supabase.auth.admin.delete_user(auth_id)

        logger.debug(f"DELETE - {router.prefix}/users\nSuccessfully deleted user {user_id}.")

        return JSONResponse(
            status_code=status.HTTP_200_OK,
            content={"message": "Successfully deleted user."},
        )
    except Exception as e:
        logger.exception(f"Error deleting user {user_id}: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=e.detail if hasattr(e, 'detail') else str(e)
        )
