#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
AI能耗与碳排放知识库 RAG 检索系统
基于 jieba + TF-IDF + FAISS 的轻量实现
"""

import os
import re
import sys
import json
import math
import pickle
import numpy as np
import jieba
from collections import Counter, defaultdict

# 知识库路径（相对于 greenconcierge/ 根目录）
KB_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "knowledge_base")
INDEX_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "data")

# 停用词
STOP_WORDS = set([
    "的", "了", "和", "是", "在", "有", "我", "他", "她", "它", "们", "这", "那",
    "个", "就", "都", "而", "及", "与", "或", "等", "也", "还", "又", "再", "更",
    "很", "最", "非常", "可以", "能够", "需要", "应该", "必须", "因为", "所以",
    "如果", "但是", "然而", "虽然", "尽管", "不仅", "而且", "无论", "还是", "一",
    "二", "三", "四", "五", "六", "七", "八", "九", "十", "百", "千", "万", "亿",
    "to", "the", "a", "an", "is", "are", "was", "were", "be", "been", "being",
    "have", "has", "had", "do", "does", "did", "will", "would", "could", "should",
    "may", "might", "must", "shall", "can", "need", "dare", "ought", "used",
    "and", "or", "but", "if", "then", "else", "when", "where", "why", "how",
    "all", "any", "both", "each", "few", "more", "most", "other", "some", "such",
    "no", "nor", "not", "only", "own", "same", "so", "than", "too", "very",
    "just", "because", "as", "until", "while", "of", "at", "by", "for", "with",
    "about", "against", "between", "into", "through", "during", "before", "after",
    "above", "below", "from", "up", "down", "in", "out", "on", "off", "over",
    "under", "again", "further", "once", "here", "there", "what", "which", "who",
    "whom", "this", "that", "these", "those", "it", "its", "i", "me", "my",
    "we", "our", "ours", "you", "your", "yours", "he", "him", "his", "she",
    "her", "hers", "they", "them", "their", "theirs", "what", "which", "who",
])


class TextChunker:
    """文档切分器"""
    
    def __init__(self, chunk_size=500, overlap=100):
        self.chunk_size = chunk_size
        self.overlap = overlap
    
    def split_text(self, text, source_file):
        """按段落+字数切分"""
        # 先按空行分段
        paragraphs = re.split(r'\n\s*\n', text.strip())
        chunks = []
        current_chunk = ""
        current_title = ""
        
        for para in paragraphs:
            para = para.strip()
            if not para:
                continue
            
            # 检测标题
            if para.startswith('#'):
                current_title = para.lstrip('#').strip()
                # 标题单独成块
                if current_chunk:
                    chunks.append(self._make_chunk(current_chunk, source_file, current_title))
                    current_chunk = ""
                chunks.append(self._make_chunk(para, source_file, current_title))
                continue
            
            # 表格行不拆开
            if para.startswith('|'):
                if current_chunk:
                    current_chunk += "\n\n" + para
                else:
                    current_chunk = para
                continue
            
            # 代码块不拆开
            if para.startswith('```'):
                if current_chunk:
                    chunks.append(self._make_chunk(current_chunk, source_file, current_title))
                    current_chunk = ""
                chunks.append(self._make_chunk(para, source_file, current_title))
                continue
            
            # 普通段落
            if len(current_chunk) + len(para) < self.chunk_size:
                if current_chunk:
                    current_chunk += "\n\n" + para
                else:
                    current_chunk = para
            else:
                if current_chunk:
                    chunks.append(self._make_chunk(current_chunk, source_file, current_title))
                # 长段落再切
                if len(para) > self.chunk_size:
                    for i in range(0, len(para), self.chunk_size - self.overlap):
                        sub = para[i:i + self.chunk_size]
                        chunks.append(self._make_chunk(sub, source_file, current_title))
                    current_chunk = ""
                else:
                    current_chunk = para
        
        if current_chunk:
            chunks.append(self._make_chunk(current_chunk, source_file, current_title))
        
        return chunks
    
    def _make_chunk(self, text, source_file, title):
        return {
            "text": text.strip(),
            "source": os.path.basename(source_file),
            "title": title,
            "char_count": len(text.strip())
        }


class Tokenizer:
    """中英文混合分词器"""
    
    def __init__(self):
        # 添加领域专有词
        domain_words = [
            "碳排放", "碳足迹", "碳强度", "电能使用效率", "数据中心",
            "大语言模型", "推理成本", "训练能耗", "隐含碳",
            "可再生能源", "核能", "光伏发电", "风力发电",
            "液冷", "风冷", "浸没式", "冷板",
            "混合专家", "参数规模", "上下文长度", "批量大小",
            "检索增强生成", "向量数据库", "语义检索",
            "生态环境部", "国家发改委",
            "每token能耗", "每百万token",
        ]
        for w in domain_words:
            jieba.add_word(w)
    
    def tokenize(self, text):
        """分词，返回词列表"""
        # 去除特殊字符但保留数字和单位
        text = re.sub(r'[^\w\u4e00-\u9fff\s\.\-]', ' ', text)
        # jieba分词
        words = jieba.lcut(text.lower())
        # 过滤停用词和单字符
        words = [w for w in words if w.strip() and w not in STOP_WORDS and len(w) > 1]
        return words


class TFIDFVectorizer:
    """TF-IDF向量化器"""
    
    def __init__(self):
        self.vocab = {}  # 词 -> 索引
        self.idf = {}    # 词 -> IDF值
        self.vocab_built = False
    
    def build_vocab(self, tokenized_docs):
        """从文档集构建词表和IDF"""
        doc_count = len(tokenized_docs)
        word_doc_freq = defaultdict(int)
        
        for tokens in tokenized_docs:
            unique_tokens = set(tokens)
            for token in unique_tokens:
                word_doc_freq[token] += 1
        
        # 过滤低频词（只在1个文档出现且不是数字/专有词）
        self.vocab = {}
        idx = 0
        for word, freq in word_doc_freq.items():
            if freq >= 1:  # 保留所有词，小语料库
                self.vocab[word] = idx
                idx += 1
        
        # 计算IDF (平滑)
        for word, i in self.vocab.items():
            df = word_doc_freq.get(word, 0)
            self.idf[word] = math.log((doc_count + 1) / (df + 1)) + 1
        
        self.vocab_built = True
    
    def transform(self, tokenized_doc):
        """将单篇文档转为TF-IDF向量"""
        if not self.vocab_built:
            raise ValueError("Vocabulary not built yet")
        
        vec = np.zeros(len(self.vocab), dtype=np.float32)
        if not tokenized_doc:
            return vec
        
        tf = Counter(tokenized_doc)
        total = len(tokenized_doc)
        
        for word, count in tf.items():
            if word in self.vocab:
                idx = self.vocab[word]
                tf_val = count / total
                vec[idx] = tf_val * self.idf.get(word, 1.0)
        
        # L2归一化
        norm = np.linalg.norm(vec)
        if norm > 0:
            vec = vec / norm
        
        return vec
    
    def transform_batch(self, tokenized_docs):
        """批量转换"""
        vectors = []
        for doc in tokenized_docs:
            vectors.append(self.transform(doc))
        return np.array(vectors, dtype=np.float32)


class RAGRetriever:
    """RAG检索器"""
    
    def __init__(self):
        self.chunker = TextChunker(chunk_size=600, overlap=100)
        self.tokenizer = Tokenizer()
        self.vectorizer = TFIDFVectorizer()
        self.chunks = []
        self.index = None
        self.index_built = False
    
    def load_knowledge_base(self, kb_dir=None):
        """加载知识库并构建索引"""
        if kb_dir is None:
            kb_dir = KB_DIR
        
        print(f"[RAG] 加载知识库: {kb_dir}", file=sys.stderr)
        
        # 加载所有markdown文件
        all_chunks = []
        md_files = sorted([f for f in os.listdir(kb_dir) if f.endswith('.md')])
        
        for md_file in md_files:
            filepath = os.path.join(kb_dir, md_file)
            with open(filepath, 'r', encoding='utf-8') as f:
                content = f.read()
            chunks = self.chunker.split_text(content, md_file)
            all_chunks.extend(chunks)
            print(f"  - {md_file}: {len(chunks)} 个片段", file=sys.stderr)
        
        self.chunks = all_chunks
        print(f"[RAG] 总计 {len(self.chunks)} 个文本片段", file=sys.stderr)
        
        # 分词
        print("[RAG] 分词中...", file=sys.stderr)
        tokenized = [self.tokenizer.tokenize(c["text"]) for c in self.chunks]
        
        # 构建词表和向量
        print("[RAG] 构建TF-IDF向量...", file=sys.stderr)
        self.vectorizer.build_vocab(tokenized)
        vectors = self.vectorizer.transform_batch(tokenized)
        
        # 构建FAISS索引
        print("[RAG] 构建FAISS索引...", file=sys.stderr)
        try:
            import faiss
            dim = vectors.shape[1]
            self.index = faiss.IndexFlatIP(dim)  # 内积，已归一化即余弦相似度
            self.index.add(vectors)
            self.index_built = True
            print(f"[RAG] 索引构建完成，维度={dim}, 向量数={self.index.ntotal}", file=sys.stderr)
        except ImportError:
            print("[RAG] FAISS不可用，使用numpy暴力检索", file=sys.stderr)
            self.index = vectors
            self.index_built = True
        
        return self
    
    def search(self, query, top_k=5, min_score=0.1):
        """检索相关片段"""
        if not self.index_built:
            raise ValueError("Index not built. Call load_knowledge_base() first.")
        
        # 查询向量化
        query_tokens = self.tokenizer.tokenize(query)
        query_vec = self.vectorizer.transform(query_tokens).reshape(1, -1)
        
        # 检索
        if hasattr(self.index, 'search'):
            # FAISS
            scores, indices = self.index.search(query_vec, top_k)
            results = []
            for i, (score, idx) in enumerate(zip(scores[0], indices[0])):
                if idx >= 0 and score >= min_score:
                    chunk = self.chunks[idx].copy()
                    chunk["score"] = float(score)
                    chunk["rank"] = i + 1
                    results.append(chunk)
        else:
            # numpy
            similarities = np.dot(self.index, query_vec.T).flatten()
            top_indices = np.argsort(similarities)[::-1][:top_k]
            results = []
            for i, idx in enumerate(top_indices):
                score = similarities[idx]
                if score >= min_score:
                    chunk = self.chunks[idx].copy()
                    chunk["score"] = float(score)
                    chunk["rank"] = i + 1
                    results.append(chunk)
        
        return results
    
    def get_context(self, query, top_k=5):
        """获取用于LLM的上下文"""
        results = self.search(query, top_k=top_k)
        if not results:
            return "", []
        
        context_parts = []
        for r in results:
            context_parts.append(
                f"【来源: {r['source']} | 相关度: {r['score']:.3f}】\n{r['text']}"
            )
        
        context = "\n\n---\n\n".join(context_parts)
        return context, results
    
    def save_index(self, path=None):
        """保存索引"""
        if path is None:
            path = os.path.join(INDEX_DIR, "rag_index.pkl")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        
        data = {
            "chunks": self.chunks,
            "vocab": self.vectorizer.vocab,
            "idf": self.vectorizer.idf,
        }
        
        if hasattr(self.index, 'search'):
            import faiss
            data["faiss_index"] = faiss.serialize_index(self.index)
        else:
            data["numpy_index"] = self.index
        
        with open(path, 'wb') as f:
            pickle.dump(data, f)
        print(f"[RAG] 索引已保存: {path}", file=sys.stderr)
    
    def load_index(self, path=None):
        """加载索引"""
        if path is None:
            path = os.path.join(INDEX_DIR, "rag_index.pkl")
        
        if not os.path.exists(path):
            return False
        
        with open(path, 'rb') as f:
            data = pickle.load(f)
        
        self.chunks = data["chunks"]
        self.vectorizer.vocab = data["vocab"]
        self.vectorizer.idf = data["idf"]
        self.vectorizer.vocab_built = True
        
        if "faiss_index" in data:
            import faiss
            self.index = faiss.deserialize_index(data["faiss_index"])
        else:
            self.index = data["numpy_index"]
        
        self.index_built = True
        print(f"[RAG] 索引已加载: {path} ({len(self.chunks)} 片段)", file=sys.stderr)
        return True


# 全局单例
_retriever = None

def get_retriever():
    """获取全局检索器（懒加载）"""
    global _retriever
    if _retriever is None:
        _retriever = RAGRetriever()
        # 尝试加载已有索引，否则构建
        if not _retriever.load_index():
            _retriever.load_knowledge_base()
            _retriever.save_index()
    return _retriever

def rag_query(query, top_k=5):
    """便捷查询接口"""
    retriever = get_retriever()
    context, results = retriever.get_context(query, top_k=top_k)
    return {
        "query": query,
        "context": context,
        "results": results,
        "result_count": len(results)
    }


if __name__ == "__main__":
    # 测试
    retriever = get_retriever()
    
    test_queries = [
        "H100 GPU的功耗是多少",
        "中国电网碳强度是多少",
        "PUE是什么意思",
        "如何计算大模型的碳排放",
        "CodeCarbon怎么用",
    ]
    
    for q in test_queries:
        print(f"\n{'='*60}")
        print(f"查询: {q}")
        print('='*60)
        results = retriever.search(q, top_k=3)
        for r in results:
            print(f"\n[分数: {r['score']:.3f}] [来源: {r['source']}]")
            print(r['text'][:200] + "..." if len(r['text']) > 200 else r['text'])
