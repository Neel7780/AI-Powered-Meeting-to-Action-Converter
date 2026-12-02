"""Aggregated API router mounting all modular domain endpoints."""

from fastapi import APIRouter

from app.api import (
    analytics,
    audio,
    auth,
    calendar,
    chat,
    extraction,
    followup,
    github,
    health,
    meeting_automation,
    meetings,
    review,
    slack,
    task_agent,
    task_submissions,
    tasks,
    velocity,
    workspaces,
)

api_router = APIRouter()

# Core service endpoints
api_router.include_router(health.router, tags=["Health"])
api_router.include_router(auth.router, tags=["Auth"])

# Sprint 1 Vertical Slice routers
api_router.include_router(workspaces.router, prefix="/workspaces", tags=["Workspaces"])
api_router.include_router(meetings.router, tags=["Meetings"])
api_router.include_router(audio.router, tags=["Audio & Speaker Diarization"])
api_router.include_router(review.router, tags=["Review & Approval"])
api_router.include_router(followup.router, prefix="/meetings", tags=["Follow-Up"])

# Sprint 2 Tasks & Dependencies (Task 6)
api_router.include_router(tasks.router, prefix="/workspaces", tags=["Tasks"])
api_router.include_router(task_agent.router, prefix="/workspaces", tags=["Agent Tasks"])
api_router.include_router(task_submissions.router, prefix="/workspaces", tags=["Task submissions"])

# Sprint 2 Analytics (Task 7)
api_router.include_router(analytics.router, prefix="/workspaces", tags=["Workspace Analytics"])

# Sprint 3 Velocity & Meeting Progress Tracker
api_router.include_router(velocity.router, prefix="/workspaces", tags=["Sprint Velocity"])

# Calendar integration endpoints
api_router.include_router(calendar.router, prefix="/calendar", tags=["Calendar"])
api_router.include_router(github.router, tags=["GitHub Integration"])
api_router.include_router(slack.router, tags=["Slack Integration"])

# AI extraction (BE-3)
api_router.include_router(extraction.router, tags=["Extraction"])

# Meeting Chatbot & Workspace Chat API
api_router.include_router(chat.router, prefix="/chat", tags=["Chat & Meeting Chatbot"])

# Online Meeting Automation (Sprint 2 - Task 1: Madhav Chauhan)
api_router.include_router(meeting_automation.router, tags=["Online Meeting Automation"])
