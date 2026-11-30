import { NextRequest, NextResponse } from "next/server";
import { prisma } from "@/lib/prisma";
import { createServerSupabaseClient } from "@/lib/supabase/server";
import { postPython } from "@/lib/python-api";

type FollowupResult = { success: boolean; suggestions: string[] };

export async function POST(request: NextRequest) {
  try {
    const supabase = await createServerSupabaseClient();
    const { data: { user }, error } = await supabase.auth.getUser();
    if (error || !user) return NextResponse.json({ error: "Unauthorized" }, { status: 401 });

    const body = await request.json();
    const sessionId = typeof body.sessionId === "string" ? body.sessionId : "";
    const lastMessage = typeof body.lastMessage === "string" ? body.lastMessage.trim() : "";
    if (!sessionId || !lastMessage) return NextResponse.json({ error: "sessionId and lastMessage are required" }, { status: 400 });

    const session = await prisma.brainstormingSession.findFirst({ where: { id: sessionId, userId: user.id }, select: { id: true } });
    if (!session) return NextResponse.json({ error: "Session not found" }, { status: 404 });

    const result = await postPython<FollowupResult>("/api/v1/suggestions/followup", {
      lastMessage,
      conversationHistory: Array.isArray(body.conversationHistory) ? body.conversationHistory : [],
      context: body.context && typeof body.context === "object" ? body.context : {},
      suggestion_type: "followup",
    });
    return NextResponse.json({ success: result.success, suggestions: result.suggestions || [] });
  } catch (error) {
    console.error("Failed to generate followup suggestions", error);
    return NextResponse.json({ error: "Suggestion service unavailable", suggestions: [] }, { status: 502 });
  }
}
