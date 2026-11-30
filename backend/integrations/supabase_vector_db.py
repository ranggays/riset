import json
import logging
import os
import numpy as np
from supabase import create_client, Client
from langchain_google_genai import GoogleGenerativeAIEmbeddings
from typing import List, Dict, Any, Optional
import uuid
from dotenv import load_dotenv
from langchain_openai import OpenAIEmbeddings

load_dotenv()
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY") or os.getenv("GOOGLE_API_KEY")
if not OPENAI_API_KEY:
    raise ValueError("OPENAI_API_KEY not found in environment variables")

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

EMBEDDING_MODEL = OpenAIEmbeddings(
    model="text-embedding-3-small",   
    openai_api_key=OPENAI_API_KEY
)

class SupabaseVectorDb:
    def __init__(
        self,
        table_name: str = "documents",
        supabase_url: str = None,
        supabase_key: str = None
    ):
        """
        Inisialisasi Supabase Vector Database
        
        Args:
            table_name: Nama tabel di Supabase
            supabase_url: URL Supabase project
            supabase_key: Supabase service role key
        """
        self.table_name = table_name
        self.embedding_function = EMBEDDING_MODEL
        
        self.supabase_url = supabase_url or os.getenv("SUPABASE_URL")
        self.supabase_key = supabase_key or os.getenv("SUPABASE_SERVICE_KEY")
        
        if not self.supabase_url or not self.supabase_key:
            raise ValueError("Supabase URL and Service Key harus disediakan")
        
        self.client: Client = create_client(self.supabase_url, self.supabase_key)
        
        self._ensure_table_exists()
    
    def _ensure_table_exists(self):
        """
        Pastikan tabel dengan struktur yang tepat ada di Supabase
        
        Anda perlu membuat tabel ini di Supabase SQL Editor:
        
        CREATE TABLE IF NOT EXISTS documents (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            content TEXT NOT NULL,
            metadata JSONB DEFAULT '{}',
            embedding vector(768), -- Sesuaikan dimensi dengan model embedding
            created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
        );
        
        -- Buat index untuk pencarian vector
        CREATE INDEX IF NOT EXISTS documents_embedding_idx 
        ON documents USING ivfflat (embedding vector_cosine_ops);
        
        -- Enable RLS jika diperlukan
        ALTER TABLE documents ENABLE ROW LEVEL SECURITY;
        """
        print(f"Pastikan tabel '{self.table_name}' sudah dibuat di Supabase dengan struktur yang benar")
    
    def add_documents(
        self,
        texts: List[str],
        metadatas: Optional[List[Dict[str, Any]]] = None,
        ids: Optional[List[str]] = None
    ) -> List[str]:
        """
        Tambahkan dokumen ke Supabase Vector Database
        
        Args:
            texts: List teks dokumen
            metadatas: List metadata untuk setiap dokumen
            ids: List ID untuk setiap dokumen (opsional)
            
        Returns:
            List ID dokumen yang disimpan
        """
        if not texts:
            return []
        
        if ids is None:
            ids = [str(uuid.uuid4()) for _ in texts]
        
        if metadatas is None:
            metadatas = [{}] * len(texts)
        
        embeddings = self.embedding_function.embed_documents(texts)
        
        documents_data = []
        for i, (text, metadata, doc_id, embedding) in enumerate(zip(texts, metadatas, ids, embeddings)):
            documents_data.append({
                "id": doc_id,
                "content": text,
                "metadata": metadata,
                "embedding": embedding
            })
        
        try:
            result = self.client.table(self.table_name).insert(documents_data).execute()
            print(f"Berhasil menambahkan {len(documents_data)} dokumen")
            return ids
        except Exception as e:
            print(f"Error saat menambahkan dokumen: {e}")
            raise
    
    def similarity_search(
        self,
        query: str,
        k: int = 5,
        filter_metadata: Optional[Dict[str, Any]] = None
    ) -> List[Dict[str, Any]]:
        """
        Cari dokumen berdasarkan similarity dengan query, meneruskan filter metadata
        langsung ke fungsi RPC Supabase.
        """
        query_embedding = self.embedding_function.embed_query(query)

        try:

            rpc_filter_params = filter_metadata if filter_metadata is not None else {}
            
            result = self.client.rpc(
                "similarity_search", 
                {
                    "query_embedding": query_embedding,
                    "similarity_threshold": 0.1,
                    "match_count": k,
                    "table_name": self.table_name,
                    "filter_params": rpc_filter_params 
                }
            ).execute()
            
            return result.data
        except Exception as e:
            print(f"Error saat melakukan similarity search: {e}")
            return self._fallback_similarity_search(query_embedding, k, filter_metadata)

        
    def _get_all_documents(self, k: int, filter_metadata: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
        """Get all documents when query is empty"""
        try:
            query = self.client.table(self.table_name).select("*").limit(k)
            
            if filter_metadata:
                for key, value in filter_metadata.items():
                    query = query.eq(f"metadata->{key}", value)
            
            result = query.execute()
            documents = result.data or []
            
            for doc in documents:
                if isinstance(doc.get('metadata'), str):
                    try:
                        doc['metadata'] = json.loads(doc['metadata'])
                    except:
                        doc['metadata'] = {}
            
            return documents
            
        except Exception as e:
            print(f"Error getting all documents: {e}")
            return []
    
    def _fallback_similarity_search(self, query_embedding: List[float], k: int = 5, filter_metadata: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
        print("[FALLBACK] Performing fallback similarity search in Python.")
        try:
            supabase_query = self.client.table(self.table_name).select("id, content, metadata, embedding")
            
            if filter_metadata:
                for key, value_obj in filter_metadata.items():
                    if isinstance(value_obj, dict) and "in" in value_obj:
                        supabase_query = supabase_query.in_(f"metadata->>{key}", value_obj["in"])
                    else:
                        supabase_query = supabase_query.eq(f"metadata->>{key}", value_obj)

            all_documents_from_db = supabase_query.execute().data

            if not all_documents_from_db:
                print("[FALLBACK] No documents found after applying filters in fallback.")
                return []

            if not all(isinstance(x, (int, float)) for x in query_embedding):
                print(f"[FALLBACK ERROR] query_embedding contains non-numeric values: {query_embedding}")
                return []

            results_with_similarity = []
            for doc in all_documents_from_db:
                doc_embedding_raw = doc.get('embedding')
                if doc_embedding_raw:

                    try:
                        doc_embedding = json.loads(doc_embedding_raw) 
                    except json.JSONDecodeError:
                        doc_embedding = [float(x) for x in doc_embedding_raw.strip('{}').split(',')]
                    
                    if not all(isinstance(x, (int, float)) for x in doc_embedding):
                         print(f"[FALLBACK ERROR] doc_embedding for ID {doc.get('id')} contains non-numeric values: {doc_embedding}")
                         continue

                    if len(query_embedding) != len(doc_embedding):
                        logger.warning(f"Embedding length mismatch for doc ID {doc.get('id')}. Skipping.")
                        continue

                    dot_product = sum(x * y for x, y in zip(query_embedding, doc_embedding))
                    norm_query = sum(x*x for x in query_embedding)**0.5
                    norm_doc = sum(y*y for y in doc_embedding)**0.5

                    if norm_query == 0 or norm_doc == 0:
                        similarity = 0 
                    else:
                        similarity = dot_product / (norm_query * norm_doc)
                    
                    results_with_similarity.append({
                        "id": doc.get('id'),
                        "content": doc.get('content'),
                        "metadata": doc.get('metadata'),
                        "similarity": similarity 
                    })
            
            sorted_results = sorted(results_with_similarity, key=lambda x: x['similarity'], reverse=True)
            
            final_results = [r for r in sorted_results if r['similarity'] >= 0.1] 
            
            return final_results[:k]
        except Exception as e:
            logger.error(f"Error in fallback similarity search: {e}", exc_info=True)
            return []

    
    def _cosine_similarity(self, a: List[float], b: List[float]) -> float:
        """Hitung cosine similarity antara dua vector"""
        a_np = np.array(a)
        b_np = np.array(b)
        
        dot_product = np.dot(a_np, b_np)
        norm_a = np.linalg.norm(a_np)
        norm_b = np.linalg.norm(b_np)
        
        if norm_a == 0 or norm_b == 0:
            return 0
        
        return dot_product / (norm_a * norm_b)
    
    def delete_documents(self, ids: List[str]) -> bool:
        """
        Hapus dokumen berdasarkan ID
        
        Args:
            ids: List ID dokumen yang akan dihapus
            
        Returns:
            True jika berhasil
        """
        try:
            result = self.client.table(self.table_name).delete().in_("id", ids).execute()
            print(f"Berhasil menghapus {len(ids)} dokumen")
            return True
        except Exception as e:
            print(f"Error saat menghapus dokumen: {e}")
            return False
    
    def get_collection_info(self) -> Dict[str, Any]:
        """
        Dapatkan informasi tentang koleksi
        
        Returns:
            Dictionary dengan informasi koleksi
        """
        try:
            count_result = self.client.table(self.table_name).select("*", count="exact").execute()
            
            return {
                "table_name": self.table_name,
                "document_count": count_result.count,
                "embedding_model": "models/embedding-001"
            }
        except Exception as e:
            print(f"Error saat mendapatkan info koleksi: {e}")
            return {}
