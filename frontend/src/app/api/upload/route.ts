import { randomUUID } from "node:crypto";
import { NextRequest, NextResponse } from "next/server";
import { prisma } from "@/lib/prisma";
import { createServerSupabaseClient } from "@/lib/supabase/server";
import { postPython } from "@/lib/python-api";

type GeneratedNode = {
  label?: string;
  type?: string;
  title?: string | null;
  content?: string;
  att_goal?: string | null;
  att_method?: string | null;
  att_background?: string | null;
  att_future?: string | null;
  att_gaps?: string | null;
  att_url?: string | null;
};

type ProcessPDFResult = {
  success: boolean;
  document_ids?: string[];
  generated_article_node?: GeneratedNode;
  token_usage?: { input_tokens?: number; output_tokens?: number; total_tokens?: number; model_name?: string };
};

type GeneratedEdge = { from: string; to: string; relation?: string | null; label?: string | null };
type GenerateEdgesResult = { edges?: GeneratedEdge[]; token_usage?: ProcessPDFResult["token_usage"] };

function progressEvent(controller: ReadableStreamDefaultController<Uint8Array>, event: Record<string, unknown>) {
  controller.enqueue(new TextEncoder().encode(`data: ${JSON.stringify(event)}\n\n`));
}

export async function POST(request: NextRequest) {
  let form: FormData;
  try {
    form = await request.formData();
  } catch {
    return NextResponse.json({ error: "Invalid multipart upload" }, { status: 400 });
  }

  const file = form.get("file");
  const sessionId = String(form.get("sessionId") || "");
  const uploadId = String(form.get("uploadId") || randomUUID());
  if (!(file instanceof File) || !sessionId) {
    return NextResponse.json({ error: "A PDF file and sessionId are required" }, { status: 400 });
  }
  if (!file.name.toLowerCase().endsWith(".pdf") || file.size === 0 || file.size > 30 * 1024 * 1024) {
    return NextResponse.json({ error: "Upload a non-empty PDF smaller than 30 MB" }, { status: 400 });
  }

  const supabase = await createServerSupabaseClient();
  const { data: { user }, error: authError } = await supabase.auth.getUser();
  if (authError || !user) return NextResponse.json({ error: "Unauthorized" }, { status: 401 });

  const session = await prisma.brainstormingSession.findFirst({ where: { id: sessionId, userId: user.id }, select: { id: true } });
  if (!session) return NextResponse.json({ error: "Session not found" }, { status: 404 });

  const articleId = randomUUID();
  const nodeId = randomUUID();
  const safeName = file.name.replace(/[^\w.-]/g, "_");
  const storagePath = `${user.id}/${randomUUID()}-${safeName}`;
  const title = String(form.get("title") || file.name.replace(/\.pdf$/i, ""));
  let cancelled = false;
  const stream = new ReadableStream<Uint8Array>({
    async start(controller) {
      const emit = (event: Record<string, unknown>) => {
        if (!cancelled) progressEvent(controller, event);
      };
      let uploaded = false;
      let documentIds: string[] = [];
      try {
        emit({ type: "progress", stage: "uploading_file", progress: 10, message: "Mengunggah file ke cloud storage..." });
        const { error: uploadError } = await supabase.storage.from("uploads").upload(storagePath, Buffer.from(await file.arrayBuffer()), {
          contentType: "application/pdf",
          upsert: false,
        });
        if (uploadError) throw new Error(`Upload failed: ${uploadError.message}`);
        uploaded = true;

        const { data: { publicUrl } } = supabase.storage.from("uploads").getPublicUrl(storagePath);
        emit({ type: "progress", stage: "ai_processing", progress: 30, message: "AI sedang membaca dan menganalisis dokumen..." });
        const processed = await postPython<ProcessPDFResult>("/api/v1/documents/process", {
          pdf_url: publicUrl,
          session_id: sessionId,
          node_id: articleId,
          metadata: { title, article_id: articleId },
        });
        documentIds = processed.document_ids || [];
        const generatedNode = processed.generated_article_node;
        if (!processed.success || !generatedNode) throw new Error("Python did not return a generated article node");

        emit({ type: "progress", stage: "generating_edges", progress: 60, message: "Menganalisis hubungan dengan dokumen lain..." });
        const existingArticles = await prisma.article.findMany({ where: { sessionId }, select: { id: true } });
        const existingArticleIds = existingArticles.map((article) => article.id);
        const existingNodes = await prisma.node.findMany({
          where: { articleId: { in: existingArticleIds } },
          select: { id: true, label: true, title: true, att_goal: true, att_method: true, att_background: true, att_future: true, att_gaps: true, att_url: true, articleId: true },
        });
        const newNode = {
          id: nodeId,
          label: generatedNode.label || "Ringkasan Artikel",
          title: title,
          type: generatedNode.type || "article",
          content: generatedNode.content || "",
          att_url: generatedNode.att_url || publicUrl,
          articleId,
          att_goal: generatedNode.att_goal || null,
          att_method: generatedNode.att_method || null,
          att_background: generatedNode.att_background || null,
          att_future: generatedNode.att_future || null,
          att_gaps: generatedNode.att_gaps || null,
        };

        let generatedEdges: GeneratedEdge[] = [];
        let edgeUsage: ProcessPDFResult["token_usage"] = undefined;
        if (existingNodes.length > 0) {
          emit({ type: "progress", stage: "generating_edges", progress: 72, message: "Membuat koneksi antarartikel..." });
          const result = await postPython<GenerateEdgesResult>("/api/v1/graph/edges", {
            all_nodes_data: [...existingNodes, newNode],
          });
          generatedEdges = Array.isArray(result.edges) ? result.edges : [];
          edgeUsage = result.token_usage;
        }

        const allowedNodes = new Set([...existingNodes.map((node) => node.id), nodeId]);
        const existingEdges = await prisma.edge.findMany({
          where: { articleId: { in: existingArticleIds } },
          select: { fromId: true, toId: true, relation: true },
        });
        const edgeKeys = new Set(existingEdges.map((edge) => `${edge.fromId}:${edge.toId}:${edge.relation || "related_to"}`));
        const validEdges = generatedEdges.filter((edge) => {
          if (!allowedNodes.has(edge.from) || !allowedNodes.has(edge.to) || edge.from === edge.to) return false;
          if (edge.from !== nodeId && edge.to !== nodeId) return false;
          const key = `${edge.from}:${edge.to}:${edge.relation || "related_to"}`;
          if (edgeKeys.has(key)) return false;
          edgeKeys.add(key);
          return true;
        });

        emit({ type: "progress", stage: "saving_database", progress: 85, message: "Menyimpan artikel dan relasi..." });
        const nodeUsage = processed.token_usage || {};
        const inputTokens = (nodeUsage.input_tokens || 0) + (edgeUsage?.input_tokens || 0);
        const outputTokens = (nodeUsage.output_tokens || 0) + (edgeUsage?.output_tokens || 0);
        const totalTokens = (nodeUsage.total_tokens || 0) + (edgeUsage?.total_tokens || 0);

        const [article, parentNode, edges] = await prisma.$transaction(async (tx) => {
          const createdArticle = await tx.article.create({
            data: {
              id: articleId,
              title,
              filePath: publicUrl,
              userId: user.id,
              sessionId,
              author: String(form.get("author") || "") || null,
              year: String(form.get("year") || "") || null,
              abstract: String(form.get("abstract") || "") || null,
              keywords: String(form.get("keywords") || "") || null,
              doi: String(form.get("doi") || "") || null,
              updateAt: new Date(),
            },
          });
          const createdNode = await tx.node.create({ data: newNode });
          const createdEdges = [];
          for (const edge of validEdges) {
            createdEdges.push(await tx.edge.create({
              data: {
                id: randomUUID(),
                fromId: edge.from,
                toId: edge.to,
                label: edge.label || "related_to",
                relation: edge.relation || "related_to",
                color: "gray",
                articleId,
              },
            }));
          }
          if (totalTokens > 0) {
            await tx.tokenUsage.create({
              data: {
                id: randomUUID(), userId: user.id, sessionId, tokensUsed: totalTokens,
                inputTokens, outputTokens, model: nodeUsage.model_name || "gpt-4o",
                purpose: "upload-analysis",
                metadata: { articleId, articleTitle: title },
              },
            });
          }
          return [createdArticle, createdNode, createdEdges] as const;
        });

        emit({
          type: "complete", stage: "completed", progress: 100, message: "Upload berhasil diselesaikan!",
          result: { uploadId, article, parentNode, edges },
        });
      } catch (error) {
        if (documentIds.length) {
          await postPython("/api/v1/documents/chunks/delete", { document_ids: documentIds }).catch((cleanupError) => {
            console.error("Could not remove processed vector chunks", cleanupError);
          });
        }
        if (uploaded) {
          await supabase.storage.from("uploads").remove([storagePath]).catch((cleanupError) => {
            console.error("Could not remove uploaded PDF", cleanupError);
          });
        }
        const message = error instanceof Error ? error.message : "Unknown upload error";
        console.error("Upload processing failed", error);
        emit({ type: "error", stage: "error", progress: 0, message });
      } finally {
        if (!cancelled) controller.close();
      }
    },
    cancel() {
      cancelled = true;
    },
  });

  return new Response(stream, {
    headers: {
      "Content-Type": "text/event-stream; charset=utf-8",
      "Cache-Control": "no-cache, no-transform",
      Connection: "keep-alive",
      "X-Upload-Id": uploadId,
    },
  });
}
