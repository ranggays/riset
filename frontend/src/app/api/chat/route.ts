import { randomUUID } from "node:crypto";
import { NextResponse, type NextRequest } from "next/server";
import type { Prisma } from "@/generated/prisma/client";
import { prisma } from "@/lib/prisma";
import { createServerSupabaseClient } from "@/lib/supabase/server";
import { postPython, PythonServiceError } from "@/lib/python-api";

type ChatMode = "general" | "single_node" | "multi_nodes";
type ChatResult = {
  success: boolean;
  response?: string;
  references?: unknown[];
  usage_metadata?: Record<string, unknown> | null;
  metadata?: Record<string, unknown>;
};

export async function GET(request: NextRequest) {
  try {
    const supabase = await createServerSupabaseClient();
    const { data: { user }, error } = await supabase.auth.getUser();
    if (error || !user) return NextResponse.json({ error: "Unauthorized" }, { status: 401 });

    const sessionId = request.nextUrl.searchParams.get("sessionId");
    const page = Number(request.nextUrl.searchParams.get("page") || 1);
    const limit = Number(request.nextUrl.searchParams.get("limit") || 3);
    if (!sessionId) return NextResponse.json({ error: "sessionId is required" }, { status: 400 });
    if (!Number.isInteger(page) || page < 1 || !Number.isInteger(limit) || limit < 1 || limit > 100) {
      return NextResponse.json({ error: "Invalid page or limit" }, { status: 400 });
    }

    const session = await prisma.brainstormingSession.findFirst({ where: { id: sessionId, userId: user.id } });
    if (!session) return NextResponse.json({ error: "Session not found" }, { status: 404 });

    const [total, newestFirst] = await Promise.all([
      prisma.chatMessage.count({ where: { sessionId } }),
      prisma.chatMessage.findMany({
        where: { sessionId },
        orderBy: [{ createdAt: "desc" }, { id: "desc" }],
        skip: (page - 1) * limit,
        take: limit,
      }),
    ]);

    return NextResponse.json({
      messages: newestFirst.reverse(),
      total,
      hasMore: page * limit < total,
      currentPage: page,
      totalPages: Math.ceil(total / limit),
    });
  } catch (error) {
    console.error("Failed to load chat history", error);
    return NextResponse.json({ error: "Internal server error" }, { status: 500 });
  }
}

export async function POST(request: NextRequest) {
  try {
    const supabase = await createServerSupabaseClient();
    const { data: { user }, error: authError } = await supabase.auth.getUser();
    if (authError || !user) return NextResponse.json({ error: "Unauthorized" }, { status: 401 });

    const body = await request.json();
    const sessionId = typeof body.sessionId === "string" ? body.sessionId : "";
    const question = typeof body.question === "string" ? body.question.trim() : "";
    const contextNodeIds = Array.isArray(body.contextNodeIds) ? body.contextNodeIds.filter((id: unknown): id is string => typeof id === "string") : [];
    const contextEdgeIds = Array.isArray(body.contextEdgeIds) ? body.contextEdgeIds.filter((id: unknown): id is string => typeof id === "string") : [];
    const nodeIds = Array.isArray(body.nodeIds) ? body.nodeIds.filter((id: unknown): id is string => typeof id === "string") : [];
    const nodeId = typeof body.nodeId === "string" ? body.nodeId : undefined;

    if (!sessionId || !question) return NextResponse.json({ error: "sessionId and question are required" }, { status: 400 });
    const session = await prisma.brainstormingSession.findFirst({ where: { id: sessionId, userId: user.id } });
    if (!session) return NextResponse.json({ error: "Session not found" }, { status: 404 });

    const requestedMode = body.mode;
    let mode: ChatMode = "general";
    if (requestedMode === "single_node" || requestedMode === "single node" || nodeId) mode = "single_node";
    if (requestedMode === "multi_nodes" || requestedMode === "multiple node" || nodeIds.length > 1) mode = "multi_nodes";

    const selectedNodeIds = [...new Set([
      ...contextNodeIds,
      ...(nodeId ? [nodeId] : []),
      ...(mode === "multi_nodes" ? nodeIds : []),
    ])];
    const sessionArticles = await prisma.article.findMany({ where: { sessionId }, select: { id: true } });
    const sessionArticleIds = sessionArticles.map((article) => article.id);

    const selectedNodes = await prisma.node.findMany({
      where: { id: { in: selectedNodeIds }, articleId: { in: sessionArticleIds } },
      select: {
        id: true, articleId: true, label: true, title: true, type: true, content: true,
        att_goal: true, att_method: true, att_background: true, att_future: true, att_gaps: true, att_url: true,
      },
    });
    if (selectedNodes.length !== selectedNodeIds.length) {
      return NextResponse.json({ error: "One or more selected nodes are not in this session" }, { status: 400 });
    }
    const selectedEdges = contextEdgeIds.length
      ? await prisma.edge.findMany({
        where: { id: { in: contextEdgeIds }, articleId: { in: sessionArticleIds } },
        select: { id: true, fromId: true, toId: true, label: true, relation: true, color: true, articleId: true },
      })
      : [];
    if (contextEdgeIds.length) {
      if (selectedEdges.length !== new Set(contextEdgeIds).size) {
        return NextResponse.json({ error: "One or more selected edges are not in this session" }, { status: 400 });
      }
    }

    const articleIds = [...new Set(selectedNodes.map((node) => node.articleId))];

    const result = await postPython<ChatResult>("/api/v1/chat", {
      question,
      session_id: sessionId,
      mode,
      node_id: nodeId ?? (mode === "single_node" ? selectedNodeIds[0] : undefined),
      node_ids: mode === "multi_nodes" ? (nodeIds.length ? nodeIds : selectedNodeIds) : undefined,
      context_node_ids: contextNodeIds,
      context_edge_ids: contextEdgeIds,
      context_article_ids: articleIds,
      context_data: { nodes: selectedNodes, edges: selectedEdges },
      force_web: Boolean(body.forceWeb),
    });

    const answer = result.response || "Tidak ada jawaban yang ditemukan.";
    const references = Array.isArray(result.references) ? result.references : [];
    await prisma.$transaction([
      prisma.chatMessage.create({
        data: {
          id: randomUUID(), sessionId, role: "user", content: question,
          contextNodeIds, contextEdgeIds, references: [],
        },
      }),
      prisma.chatMessage.create({
        data: {
          id: randomUUID(), sessionId, role: "assistant", content: answer,
          contextNodeIds, contextEdgeIds, references: references as Prisma.InputJsonValue,
        },
      }),
    ]);

    return NextResponse.json({ ...result, answer, references });
  } catch (error) {
    console.error("Chat request failed", error);
    const message = error instanceof Error ? error.message : "AI service request failed";
    const isPythonFailure = error instanceof PythonServiceError;
    return NextResponse.json({ error: isPythonFailure ? "AI service unavailable" : "Unable to process chat request" }, { status: isPythonFailure ? 502 : 500 });
  }
}
