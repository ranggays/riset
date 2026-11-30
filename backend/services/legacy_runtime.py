#main.py
import os
import random
import uuid
import httpx
from datetime import datetime
from fastapi import HTTPException
from langchain_text_splitters import RecursiveCharacterTextSplitter
from typing import Optional, List, Dict, Any
from dotenv import load_dotenv
from langchain_google_genai import GoogleGenerativeAIEmbeddings, ChatGoogleGenerativeAI

from services.agentic import *
from integrations.supabase_vector_db import SupabaseVectorDb

from services.graph import graph_service
from PyPDF2 import PdfReader
from io import BytesIO
import traceback
import logging 
from fastapi.logger import logger as fastapi_logger
import json
import uvicorn

from langchain_openai import ChatOpenAI, OpenAIEmbeddings
from api.schemas.ai import ChatRequest, FollowupRequest, GenerateEdgesRequest, ProcessPDFRequest, SuggestionRequest

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

fastapi_logger.handlers = logger.handlers
fastapi_logger.setLevel(logger.level)

load_dotenv()
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY") or os.getenv("GOOGLE_API_KEY")
if not OPENAI_API_KEY:
    raise ValueError("OPENAI_API_KEY not found in environment variables")

model_flash = ChatOpenAI(model="gpt-4o", openai_api_key=OPENAI_API_KEY)

COLLECTION_NAME = "documents"
TABLE_NAME = "documents"

EMBEDDING_MODEL = OpenAIEmbeddings(
    model="text-embedding-3-small",
    openai_api_key=OPENAI_API_KEY
)

class SupabaseVectorWrapper:
    """Wrapper untuk SupabaseVectroDb agar kompatibel"""

    def __init__(self, table_name: str = "documents"):
        self.vector_db = SupabaseVectorDb(table_name=table_name)
        self.collection_name = table_name

    def add_documents(self, documents: List[str], metadatas: List[Dict], ids: List[str]):
        """Wrapper untuk add_documents"""
        return self.vector_db.add_documents(
            texts=documents,
            metadatas=metadatas,
            ids=ids
        )
    
    def similarity_search(self, query: str, k: int = 5, filter_metadata: Optional[Dict] = None):
        return self.vector_db.similarity_search(
            query=query,
            k=k,
            filter_metadata=filter_metadata
        )
    
    def get_collection_info(self):
        """Wrapper get collection info"""
        return self.vector_db.get_collection_info()
    
    def delete_documents(self, ids: List[str]):
        """Wrapper untuk delete documents"""
        return self.vector_db.delete_documents(ids)
    
    async def health_check(self, collection_name: Optional[str] = None) -> bool:
        try:
            print(f"[SupabaseHealthCheck] Called for: {collection_name} vs actual: {self.collection_name}")

            if collection_name and collection_name != self.collection_name:
                print(f"[SupabaseHealthCheck] Collection mismatch!")
                return False

            test = self.vector_db.similarity_search("test", k=1)
            print(f"[SupabaseHealthCheck] Similarity search results: {len(test)}")
            return True
        except Exception as e:
            print(f"[SupabaseHealthCheck] ERROR: {e}")
            return False

def init_system():
    """Initialize semua modul"""
    print("Initializing system...")
    print("Initializing with supabase...")

    try:
        supabase_db = SupabaseVectorWrapper(table_name=TABLE_NAME)
        print("v supabase vector db initalized success")
    except Exception as e:
        print(f"X failed to initialize Supabase: {e}")
        raise
    
    mcp_orchestrator = MCPOrchestrator()
    mcp_orchestrator.register_provider(VectorDBMCPProvider(supabase_db, TABLE_NAME))
    mcp_orchestrator.register_provider(WebSearchMCPProvider())
    mcp_orchestrator.register_provider(GraphDBMCPProvider())
    mcp_orchestrator.register_provider(GraphReasoningProvider())

    
    perception_module = EnhancedPerceptionModule()
    reasoning_module = EnhancedReasoningModule(mcp_orchestrator)
    action_module = EnhancedActionModule()
    learning_module = LearningModule()

    print(f"Action module: {action_module}") 
    
    return {
        "vector_db": supabase_db,
        "mcp": mcp_orchestrator,
        "perception": perception_module,
        "reasoning": reasoning_module,
        "action": action_module,
        "learning": learning_module
    }

system = init_system()
print("System initialized successfully")

async def handle_chat(request: ChatRequest):
    """Endpoint utama untuk chat"""
    try:
        print(f"Received chat request: {request.model_dump()}")

        if not request.session_id:
            raise HTTPException(
                status_code=422,
                detail="session_id is required"
            )

        valid_modes = ["general", "single_node", "multi_nodes"]
        if request.mode not in valid_modes:
            raise HTTPException(
                status_code=422,
                detail=f"Invalid mode. Must be one of: {valid_modes}"
            )

        additional_context = {}
        context_node_ids = request.context_node_ids or []
        context_edge_ids = request.context_edge_ids or []
        context_article_ids = request.context_article_ids or []

        if (not context_node_ids and 
            not context_edge_ids and 
            not context_article_ids and 
            not request.node_id and 
            not request.node_ids):
            
            return {
                "success": True,
                "response": "Anda belum memilih node",
                "references": [],
                "usage_metadata": None,
                "metadata": {
                    "perception": {},
                    "reasoning": {},
                    "action": {"action_type": "no_context"}
                }
            }

        graph_context = request.context_data or {"nodes": [], "edges": []}
        additional_context["graph"] = graph_context

        # 1. Perception
        perception_data = await system["perception"].perceive(
            user_input = request.question, 
            context={
                **additional_context,
            })
        
        # 2. Reasoning
        reasoning_result = await system["reasoning"].reason(
            perception_data,
            force_web=request.force_web,
            external_context={
                "node_ids": context_node_ids,
                "edge_ids": context_edge_ids,
            },
        )

        external_filters = {}
        if request.context_node_ids is not None:
            external_filters["node_ids"] = request.context_node_ids
        if request.context_edge_ids is not None:
            external_filters["edge_ids"] = request.context_edge_ids
        if request.context_data is not None:
            external_filters["graph_context"] = request.context_data

        if context_article_ids:
            external_filters["article_id"] = {"in": context_article_ids}
        
        # 3. Action
        unified_context = await system["mcp"].get_unified_context(
            query = request.question, 
            providers = reasoning_result.context_sources or [],
            external_filters=external_filters or None
        ) or {"providers": {}}

        if not unified_context:
            unified_context = {
                "query": request.question,
                "timestamp": datetime.now().isoformat(),
                "providers": {}
            }

        action_result = await system["action"].act(perception_data, reasoning_result, unified_context)
        
        # 4. Learning
        system["learning"].record_interaction(
            interaction_id = request.session_id,
            perception_data = perception_data,
            reasoning_result = reasoning_result,
            action_result = action_result,
            context_ids={
                "nodes": request.context_node_ids or [],
                "edges": request.context_edge_ids or [],
            }
        )
        
        return {
            "success": True,
            "response": action_result.response,
            "references": action_result.references,
            "usage_metadata": action_result.usage_metadata,
            "metadata": {
                "perception": perception_data.__dict__,
                "reasoning": reasoning_result.__dict__,
                "action": action_result.__dict__
            }
        }
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error processing chat: {str(e)}")
        raise HTTPException(status_code=500, detail={
            "message": "internal server error",
            "error": str(e),
            "type": type(e).__name__
        })

async def process_pdf_from_url(request: ProcessPDFRequest):
    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            response = await client.get(request.pdf_url)
            response.raise_for_status()
            
            pdf_bytes = BytesIO(response.content)
            
            try:
                reader = PdfReader(pdf_bytes)
                full_text = "\n".join([page.extract_text() or "" for page in reader.pages])
                
                if not full_text.strip():
                    raise HTTPException(
                        status_code=422,
                        detail="PDF is empty or text extraction failed"
                    )
            except Exception as e:
                raise HTTPException(
                    status_code=422,
                    detail=f"PDF text extraction error: {str(e)}"
                )

        return await process_text_internal(full_text, request)
        
    except httpx.HTTPStatusError as e:
        raise HTTPException(
            status_code=502,
            detail=f"Failed to download PDF: {str(e)}"
        )
    except HTTPException:
        raise
    except Exception as e:
        print(f"Unexpected error: {traceback.format_exc()}")
        raise HTTPException(
            status_code=500,
            detail="Internal server error"
        )

async def process_text_internal(text: str, request: ProcessPDFRequest) -> dict:
    try:
        processed_text = preprocess_indonesian_text(text)
        
        text_splitter = RecursiveCharacterTextSplitter(
            chunk_size=1000,
            chunk_overlap=200,
            length_function=lambda x: len(x.split())
        )
        chunks = text_splitter.split_text(processed_text)

        node_id = request.node_id
        
        base_metadata = {
            "source_url": request.pdf_url or "",  
            "session_id": request.session_id or "",
            "node_id": request.node_id or "",
            "article_id": request.metadata.get("article_id"),
            "language": "id",
            "title": request.metadata.get("title")
        }
        
        additional_metadata = request.metadata or {}
        sanitized_additional_metadata = {
            k: v if v is not None else "" for k, v in additional_metadata.items()
        }
        
        final_metadata = {**base_metadata, **sanitized_additional_metadata}
        
        metadatas = [final_metadata for _ in chunks]

        chunks_ids = [
            str(uuid.uuid4()) for _ in chunks
        ]

        try:
            stored_ids = system["vector_db"].add_documents(
                documents=chunks,
                metadatas=metadatas,
                ids=chunks_ids
            )

            generated_article_node = await generate_article_summary_node(processed_text)
            logger.info(f"DEBUG: generated_article_node before returning: {generated_article_node}")

            generated_article_node['att_url'] = request.pdf_url

            token_usage = generated_article_node.pop('token_usage', {})
        
            return {
                "success": True,
                "num_chunks": len(chunks),
                "document_ids": stored_ids,
                "node_id": node_id,
                "session_id": request.session_id,
                "generated_article_node": generated_article_node,
                "token_usage": token_usage
            }
        
        except Exception as e:
            print(f"error saving to Supabase: {str(e)}")
            raise HTTPException(
                status_code=500,
                detail=f"Database error: {str(e)}"
            )
        
    except Exception as e:
        print(f"Error in text processing: {str(e)}")
        raise HTTPException(
            status_code=500,
            detail=f"Text processing error: {str(e)}"
        )
    
def preprocess_indonesian_text(text: str) -> str:
    """
    Preprocessing khusus teks Bahasa Indonesia.
    Handle karakter khusus, normalisasi, dll.
    """
    text = (
        text.replace("â€œ", '"') 
        .replace("â€ ", '"')
        .replace("â€™", "'")  
        .replace("â€˜", "'")
        .replace("â€”", "-")    
    )
    
    replacements = {
        ' tdk ': ' tidak ',
        ' yg ': ' yang ',
        ' dgn ': ' dengan ',
        ' pd ': ' pada ',
        ' jg ': ' juga '
    }
    for k, v in replacements.items():
        text = text.replace(k, v)
    
    text = ' '.join(text.split())
    
    return text

async def generate_article_summary_node(text: str) -> Dict[str, Any]:
    truncated_text = text[:50000]

    prompt = f"""
    Anda adalah agen ekstraksi informasi ahli yang membangun knowledge graph untuk penelitian akademik.

    TUGAS UTAMA:
    Ekstrak informasi terkstruktur dari artikel ilmiah berikut dalam format JSON. Gunakan urutan prioritas ekstraksi:
    1. **Cari frasa eksplisist** dalam teks yang relevan
    2. **Inferensi dari konteks** jika tidak ada frasa eksplisit
    3. Hanya isi **"Tidak ditemukan"** jika benar-benar tidak ada informasi sama sekali

    ARTIKEL ILMIAH:
    "{truncated_text}"

    ATRIBUT YANG HARUS DIEKSTRAK:
    - **title**: Judul artikel (ekstrak dari bagian judul dokumen)
    - **content**: Ringkasan komprehensif seluruh artikel (maksimal 1000 kata, Bahasa Indonesia)
    - **att_background** (Latar Belakang Penelitian): 
    Cari kata kunci: "latar belakang", "pendahuluan", "konteks penelitian", "motivasi"
    Jika tidak ada, inferensi dari bagian awal/pengantar dokumen
    - **att_goal** (Tujuan Penelitian): 
    Cari kata kunci: "tujuan", "sasaran penelitian", "maksud", "aims", "objectives"
    Jika tidak ada, inferensi dari implikasi latar belakang atau hasil yang diharapkan
    - **att_method** (Metodologi): 
    Cari kata kunci: "metode", "metodologi", "pendekatan", "prosedur", "teknik penelitian"
    Jika tidak ada, inferensi dari deskripsi proses/langkah-langkah penelitian
    - **att_future** (Penelitian Lanjutan): 
    Cari kata kunci: "penelitian lanjutan", "future work", "rekomendasi", "saran penelitian", "studi lebih lanjut"
    Jika tidak ada, inferensi dari kesimpulan atau implikasi hasil
    - **att_gaps** (Gap/Keterbatasan Penelitian): 
    Cari kata kunci: "keterbatasan", "kekurangan", "gap penelitian", "limitation", "tantangan"
    Jika tidak ada, inferensi dari pembahasan kelemahan metode/ruang lingkup

    FORMAT OUTPUT (JSON MURNI):
    {{
    "label": "Ringkasan Artikel",
    "type": "article",
    "title": "Judul Artikel dari Teks",
    "content": "Ringkasan komprehensif artikel dalam Bahasa Indonesia...",
    "att_goal": "Tujuan penelitian yang diekstrak atau diinferensi...",
    "att_method": "Metodologi yang diekstrak atau diinferensi...",
    "att_background": "Latar belakang yang diekstrak atau diinferensi...",
    "att_future": "Arahan penelitian masa depan yang diekstrak atau diinferensi...",
    "att_gaps": "Gap penelitian yang diekstrak atau diinferensi..."
    }}

    ATURAN PENTING:
    ✓ Berikan HANYA JSON murni tanpa blok kode markdown (```json)
    ✓ Semua field HARUS terisi (gunakan inferensi kontekstual sebelum "Tidak ditemukan")
    ✓ Gunakan Bahasa Indonesia yang natural dan akademis
    ✓ Fokus pada informasi substantif, bukan filler text
    """

    try:
        response = await model_flash.ainvoke(prompt)
        text_output = response.content.strip()

        token_usage = {'input_tokens': 0, 'output_tokens': 0, 'total_tokens': 0}
        
        if hasattr(response, 'usage_metadata') and response.usage_metadata:
            usage = response.usage_metadata
            token_usage = {
                'input_tokens': usage.get('input_tokens', 0),
                'output_tokens': usage.get('output_tokens', 0),
                'total_tokens': usage.get('total_tokens', 0)
            }
            logger.info(f"Successfully extracted token usage: {token_usage}")
        else:
            logger.warning("No usage_metadata found in response")
        
        cleaned_output = text_output.replace("```json", "").replace("```", "").strip()

        logger.info(f"Token usage: {token_usage}")

        parsed_node = json.loads(cleaned_output)

        parsed_node['label'] = parsed_node.get('label', 'Ringkasan Artikel')
        parsed_node['type'] = parsed_node.get('type', 'article')
        parsed_node['title'] = parsed_node.get('title', 'Untitled Article')
        parsed_node['content'] = parsed_node.get('content', '')
        parsed_node['att_goal'] = parsed_node.get('att_goal', '')
        parsed_node['att_method'] = parsed_node.get('att_method', '')
        parsed_node['att_background'] = parsed_node.get('att_background', '')
        parsed_node['att_future'] = parsed_node.get('att_future', '')
        parsed_node['att_gaps'] = parsed_node.get('att_gaps', '')

        parsed_node['token_usage'] = token_usage
        
        return parsed_node
    except Exception as e:
        logger.error(f"Error generating article summary node with AI: {traceback.format_exc()}")
        return {
            "label": "Ringkasan Artikel",
            "type": "article",
            "title": "Error Summary",
            "content": "",
            "att_goal": "",
            "att_method": "",
            "att_background": "",
            "att_future": "",
            "att_gaps": "",
            "token_usage": {'input_tokens': 0, 'output_tokens': 0, 'total_tokens': 0}
        }

async def generate_edges_from_all_nodes(all_nodes_data: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    default_token_usage = {
        "input_tokens": 0,
        "output_tokens": 0,
        "total_tokens": 0,
    }
    if len(all_nodes_data) < 2:
        logger.info("Less than 2 nodes for edge generation. Returning empty list.")
        return {
            "edges": [],
            "token_usage": default_token_usage
        }

    prompt = f"""
        Anda adalah agen analisis relasi semantik untuk knowledge graph penelitian akademik.

        TUGAS UTAMA:
        Analisis hubungan semantik antar artikel ilmiah berdasarkan kemiripan KONTEN dan MAKNA (bukan hanya kata).
        Semua konten dalam **Bahasa Indonesia**.

        JENIS RELASI YANG VALID:
        1. **same_background**: Artikel memiliki latar belakang penelitian yang serupa atau terkait
        2. **extended_method**: Artikel B mengembangkan/membangun dari metodologi artikel A
        3. **shares_goal**: Artikel memiliki tujuan penelitian yang sama atau komplementer
        4. **follows_future_work**: Artikel mewujudkan atau mengikuti arahan penelitian masa depan artikel lain
        5. **addresses_same_gap**: Kedua artikel mencoba mengatasi gap/keterbatasan yang sama

        KRITERIA PEMBUATAN RELASI:
        ✓ Harus ada **kemiripan semantik yang signifikan** (bukan hanya kesamaan topik umum)
        ✓ Fokus pada **aspek spesifik** (metode, tujuan, gap) bukan sekadar topik luas
        ✓ Berikan label deskriptif yang **menyebutkan judul artikel** dan jelaskan kemiripannya

        ARTIKEL YANG AKAN DIANALISIS:
    """

    for idx, node in enumerate(all_nodes_data):
        prompt += f"""
            --- Artikel {idx + 1} ---
            ID: {node.get('id')}
            Judul: {node.get('title', 'Untitled')}
            Latar Belakang: {node.get('att_background', 'N/A')}
            Tujuan: {node.get('att_goal', 'N/A')}
            Metodologi: {node.get('att_method', 'N/A')}
            Arahan Masa Depan: {node.get('att_future', 'N/A')}
            Gap/Keterbatasan: {node.get('att_gaps', 'N/A')}
        """

        prompt += f"""
            OUTPUT FORMAT:
            Kembalikan array JSON dengan relasi yang ditemukan. Format setiap elemen:

            ```json
            [
            {{
                "from": "<id_artikel_sumber>",
                "to": "<id_artikel_tujuan>",
                "relation": "<jenis_relasi>",
                "label": "<deskripsi SPESIFIK dalam Bahasa Indonesia yang menyebutkan judul artikel>"
            }}
            ]
            ```

            CONTOH LABEL YANG BAIK:
            ✓ "Artikel 'Evaluasi Usability Sistem XYZ' menggunakan metode yang disederhanakan dari artikel 'Studi Komprehensif SEM-PLS pada Sistem XYZ'"
            ✓ "Artikel 'Analisis Faktor Adopsi E-Learning' dan 'Implementasi Platform Digital Learning' sama-sama bertujuan meningkatkan efektivitas pembelajaran online"

            CONTOH LABEL YANG BURUK:
            ✗ "Keduanya membahas topik yang sama"
            ✗ "Artikel 1 dan Artikel 2 terkait"

            ATURAN:
            - Jika TIDAK ada relasi semantik yang signifikan, kembalikan array kosong: []
            - Jangan buat relasi hanya berdasarkan topik umum yang sama
            - Setiap relasi harus memiliki justifikasi yang jelas dan spesifik
            - Bungkus output dalam blok ```json ... ```
        """

    try:
        response = await model_flash.ainvoke(prompt) 
        text_output = response.content.strip()

        token_usage = default_token_usage.copy()
        
        if hasattr(response, 'usage_metadata') and response.usage_metadata:
            usage = response.usage_metadata 
            token_usage = {
                'input_tokens': usage.get('input_tokens', 0),
                'output_tokens': usage.get('output_tokens', 0),
                'total_tokens': usage.get('total_tokens', 0)
            }
            logger.info(f"Successfully extracted edge token usage: {token_usage}")
        else:
            logger.warning("No usage_metadata found in edge response")

        json_str = ""
        if "```json" in text_output and "```" in text_output:
            start_idx = text_output.find("```json") + len("```json")
            end_idx = text_output.find("```", start_idx)
            if start_idx != -1 and end_idx != -1:
                json_str = text_output[start_idx:end_idx].strip()
            else:
                json_str = text_output
        else:
            json_str = text_output

        logger.info(f"Edge generation token usage: {token_usage}")

        edges = json.loads(json_str)
        if isinstance(edges, list):
            return {
                "edges": edges,
                "token_usage": token_usage
            }
        
        logger.warning(f"AI response for edges was not a list: {edges}")
        return {
            "edges": edges,
            "token_usage": token_usage
        }
    except Exception as e:
        logger.error(f"Failed to generate edges with AI: {traceback.format_exc()}")
        return {
            "edges": edges,
            "token_usage": token_usage
        }

async def get_suggestions(request: SuggestionRequest):
    try:
        context = request.context or {}
        node_ids = context.get("nodeIds", [])
        edge_ids = context.get("edgeIds", [])

        context_data = {}
        if node_ids:
            context_data = await graph_service.get_graph_context(node_ids=node_ids, edge_ids=edge_ids)
        
        node_titles = [n.get("title") or n.get("label") for n in context_data.get("nodes", []) if n.get("title") or n.get("label")]
        if node_titles:
            topic_description = ", ".join(node_titles[:3])

        elif request.query and len(request.query.strip()) > 5 and request.query.lower() not in ["general", "umum", "topik umum"]:
            topic_description = "topik riset ilmiah atau brainstorming"

        else:
            topic_description = random.choice([
                "potensi riset interdisipliner di era digital",
                "inovasi dalam metode penelitian akademik",
                "tren terbaru dalam kecerdasan buatan",
                "tantangan etis dalam publikasi ilmiah",
                "kolaborasi riset global di masa depan"
            ])

        prompt = f"""Kamu adalah asisten brainstorming. Buat 5 saran eksploratif berdasarkan topik: "{topic_description}"
            Saran bisa berupa:
            - pertanyaan kritis
            - perbandingan ide
            - gap yang belum dijawab
            - metode alternatif
            - contoh penerapan di bidang lain

            Format:
            1. ...
            2. ...
            3. ...
        """

        suggestions = await system["action"].generate_suggestions(prompt)

        clean_suggestions = []
        for s in suggestions:
            if s and len(s.strip()) > 5:
                if s[0].isdigit() and s[1:3] == '. ':
                    clean_suggestions.append(s[3:].strip())
                else:
                    clean_suggestions.append(s.strip())

        return {
            "success": True,
            "suggestions": clean_suggestions[:5] or [
                f"Apa gap dari {topic_description}?",
                f"Studi kasus {topic_description}",
                f"Pendekatan alternatif untuk {topic_description}",
                f"Permasalahan utama dalam {topic_description}",
                f"Aplikasi nyata dari {topic_description}"
            ]
        }

    except Exception as e:
        print(f"Error while generating suggestions: {e}")
        return {"success": False, "suggestions": []}

async def get_followup_suggestions(request: FollowupRequest):
    try:
        conversation_context = ""
        if request.conversationHistory:
            recent_messages = request.conversationHistory[-3:] 
            conversation_context = "\n".join([
                f"{'User' if msg.get('sender') == 'user' else 'AI'}: {msg.get('text', '')[:100]}..."
                for msg in recent_messages
            ])
        
        node_context = ""
        if request.context and (request.context.get("nodeIds") or request.context.get("edgeIds")):
            node_context = f"\nContext: Berdasarkan {len(request.context.get('nodeIds', []))} nodes dan {len(request.context.get('edgeIds', []))} edges"
        
        prompt = f"""Berdasarkan jawaban AI terakhir, buat 5 pertanyaan lanjutan yang relevan dan mendalam:
            Jawaban AI terakhir: "{request.lastMessage[:300]}..."

            Konteks percakapan sebelumnya:
            {conversation_context}
            {node_context}

            Buat pertanyaan follow-up yang:
            - Menggali lebih dalam dari jawaban yang diberikan
            - Mengeksplorasi aspek praktis atau implementasi
            - Menanyakan contoh konkret atau studi kasus
            - Mempertanyakan hubungan dengan konsep lain
            - Menanyakan tentang tantangan atau limitasi

            Format: berikan 5 pertanyaan dengan format numerik (1. ... 2. ...)
            Setiap pertanyaan maksimal 10 kata dan berupa kalimat tanya.
        """
        
        suggestions = await system["action"].generate_followup_suggestions(prompt)
        
        clean_suggestions = []
        for s in suggestions:
            if len(s) > 10:
                if s[0].isdigit() and len(s) > 3 and s[1:3] == '. ':
                    clean_suggestions.append(s[3:].strip())
                else:
                    clean_suggestions.append(s.strip())
        
        return {
            "success": True,
            "suggestions": clean_suggestions[:3] or [
                f"Bagaimana cara mengimplementasikan konsep ini?",
                f"Apa tantangan utama dalam penerapannya?",
                f"Bisakah berikan contoh kasus nyata?",
                f"Bagaimana perkembangan terbaru di bidang ini?",
                f"Apa perbedaannya dengan pendekatan lain?"
            ]
        }
        
    except Exception as e:
        print(f"Followup Error: {str(e)}")
        return {
            "success": False,
            "suggestions": [
                "Bisakah dijelaskan lebih detail?",
                "Bagaimana cara praktis menerapkannya?",
                "Apa contoh kasus penggunaannya?",
                "Bagaimana tren perkembangannya?",
                "Apa kelebihan dan kekurangannya?"
            ]
        }

async def submit_feedback(interaction_id: str, feedback: str, rating: int):
    """Catat feedback pengguna"""
    try:
        system["learning"].add_user_feedback(interaction_id, feedback, rating)
        return {"success": True}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

async def system_info():
    """Get info tentang sistem"""
    return {
        "providers": list(system["mcp"].providers.keys()),
        "learning_metrics": system["learning"].get_learning_insights()
    }

async def debug_chroma_metadata(limit: int = 3):
    """Enhanced debug endpoint with proper error handling"""
    try:
        collection = system["chroma_db"].client.get_collection(COLLECTION_NAME)

        if limit == -1:
            records = collection.get(include=["metadatas", "documents"])
        else:
            records = collection.get(limit=limit, include=["metadatas", "documents"])

        total_chars = sum(len(doc) for doc in records["documents"] if doc)

        samples = []
        for i in range(min(len(records["ids"]), min(limit, 10))):
            doc = records["documents"][i] if i < len(records["documents"]) else None
            meta = records["metadatas"][i] if i < len(records["metadatas"]) else {}
            
            samples.append({
                "id": records["ids"][i],
                "metadata": meta,
                "document_preview": f"{doc[:100]}..." if doc else None
            })

        return {
            "success": True,
            "collection": COLLECTION_NAME,
            "count": len(records["ids"]),
            "total_characters": total_chars,
            "samples": samples
        }

    except Exception as e:
        logger.error(f"Debug error: {str(e)}", exc_info=True)
        return {
            "success": False,
            "error": f"Failed to retrieve metadata: {str(e)}",
            "details": {
                "collection": COLLECTION_NAME,
                "available_collections": system["chroma_db"].client.list_collections()
            }
        }

