"""Section-sized pieces of published articles, searchable for public AI answers."""

import re

from odoo import api, fields, models
from odoo.tools import SQL

from odoo.addons.qing_knowledge.services.markdown import normalize_markdown
from odoo.addons.qing_knowledge.services.search import search_terms

from ..services.public_search import meaningful_terms, question_topic, topic_terms


MAX_CHUNK_CHARS = 800
MAX_CANDIDATES = 20
# Without a matching policy subject, require several specific words as evidence.
MIN_LEXICAL_COVERAGE = 0.6
MAX_QUERY_TERMS = 20
_HEADING = re.compile(r'^(#{1,6})\s+(.+?)\s*#*\s*$')
_SENTENCE_END = re.compile(r'(?<=[。！？!?；;.])\s*')


def _pieces(text, limit=MAX_CHUNK_CHARS):
    """Split a long paragraph at sentence ends, then hard-split what is still too long."""
    if len(text) <= limit:
        return [text]
    pieces, current = [], ''
    for sentence in filter(None, _SENTENCE_END.split(text)):
        while len(sentence) > limit:
            pieces.append(sentence[:limit])
            sentence = sentence[limit:]
        if current and len(current) + len(sentence) > limit:
            pieces.append(current)
            current = ''
        current += sentence
    if current:
        pieces.append(current)
    return pieces


def split_markdown(markdown, limit=MAX_CHUNK_CHARS):
    """
    Split Markdown into chunks that stay within one heading section.

    :return: list of ``(heading path, text)``; paragraphs are packed up to ``limit`` characters
    """
    sections, path, paragraphs, current = [], [], [], []

    def flush_paragraph():
        if current:
            paragraphs.append('\n'.join(current).strip())
            current.clear()

    def flush_section():
        flush_paragraph()
        heading = ' / '.join(title for _level, title in path)
        packed = ''
        for paragraph in filter(None, paragraphs):
            for piece in _pieces(paragraph, limit):
                if packed and len(packed) + len(piece) + 2 > limit:
                    sections.append((heading, packed))
                    packed = ''
                packed = f'{packed}\n\n{piece}' if packed else piece
        if packed:
            sections.append((heading, packed))
        paragraphs.clear()

    for line in normalize_markdown(markdown or '').splitlines():
        match = _HEADING.match(line)
        if match:
            flush_section()
            level = len(match.group(1))
            path = [item for item in path if item[0] < level] + [(level, match.group(2).strip())]
        elif not line.strip():
            flush_paragraph()
        else:
            current.append(line)
    flush_section()
    return sections



class QingAiKnowledgeChunk(models.Model):
    _name = 'qing.ai.knowledge.chunk'
    _description = 'Qing AI Knowledge Chunk'
    _order = 'article_id, sequence, id'

    @api.model
    def init(self):
        self.env.cr.execute("""
            CREATE INDEX IF NOT EXISTS qing_ai_knowledge_chunk_terms_gin
            ON qing_ai_knowledge_chunk USING GIN (to_tsvector('simple', coalesce(terms, '')))
        """)

    @api.model
    def _rebuild_for_articles(self, articles):
        """Replace the chunks of ``articles`` with those of their current published revision."""
        articles = articles.sudo().exists()
        if not articles:
            return
        self.sudo().search([('article_id', 'in', articles.ids)]).unlink()
        options = self.env['qing.ai.knowledge.article.option'].sudo().search([('article_id', 'in', articles.ids)])
        options_by_article = {option.article_id.id: option for option in options}
        values = []
        for article in articles:
            revision = article.published_revision_id
            option = options_by_article.get(article.id)
            if (article.lifecycle != 'published' or not revision or not article.space_id.active
                    or not article.space_id.qing_ai_public or (option and option.exclude)
                    or article.access_mode == 'restricted'
                    or any(parent.access_mode == 'restricted' or parent.lifecycle != 'published'
                           for parent in article.ancestor_ids)):
                continue
            tags = ' '.join(revision.tag_ids.mapped('name'))
            pieces = split_markdown(revision.markdown) or [('', revision.summary or revision.title)]
            summary = revision.summary or ''
            common_questions = (option.questions or '') if option else ''
            for sequence, (heading, text) in enumerate(pieces):
                extra = f'{summary} {common_questions}' if sequence == 0 else ''
                source = f'{revision.title} {revision.title} {tags} {heading} {extra} {text}'
                section_title = heading.rsplit(' / ', 1)[-1] if heading else revision.title
                values.append({
                    'article_id': article.id, 'revision_id': revision.id, 'space_id': article.space_id.id,
                    'company_id': article.company_id.id, 'sequence': sequence,
                    'heading': heading[:500], 'content': text,
                    'terms': ' '.join([*search_terms(source), *topic_terms(f'{section_title} {text}')]),
                })
        if values:
            self.sudo().create(values)

    @api.model
    def _rebuild_for_spaces(self, spaces):
        articles = self.env['qing.knowledge.article'].sudo().search([
            ('space_id', 'in', spaces.ids), ('lifecycle', '=', 'published'),
        ])
        self._rebuild_for_articles(articles)

    @api.model
    def _public_passages_current(self, passages, spaces, *, lock=True):
        """Serialize delivery with space policy and article revision changes."""
        space_ids = sorted({passage['space_id'] for passage in passages})
        article_ids = sorted({passage['article_id'] for passage in passages})
        if not passages or not set(space_ids).issubset(spaces.ids):
            return False
        self.env.flush_all()
        if lock:
            self.env.cr.execute(SQL(
                'SELECT id FROM qing_knowledge_space WHERE id IN %s ORDER BY id FOR SHARE',
                tuple(space_ids),
            ))
        self.env.cr.execute(SQL("""
            SELECT article.id, article.published_revision_id, article.space_id
              FROM qing_knowledge_article article
              JOIN qing_knowledge_space space ON space.id = article.space_id
             WHERE article.id IN %s AND article.lifecycle = 'published'
               AND space.active AND space.qing_ai_public
               AND NOT EXISTS (SELECT 1 FROM qing_ai_knowledge_article_option AS option
                               WHERE option.article_id = article.id AND option.exclude)
              AND article.access_mode != 'restricted'
              AND NOT EXISTS (
                  SELECT 1 FROM qing_knowledge_ancestor_rel lineage
                  JOIN qing_knowledge_article parent ON parent.id = lineage.ancestor_id
                  WHERE lineage.article_id = article.id
                    AND (parent.access_mode = 'restricted' OR parent.lifecycle != 'published')
              )
             ORDER BY article.id %s
            """, tuple(article_ids), SQL('FOR SHARE OF article') if lock else SQL('')))
        current = set(self.env.cr.fetchall())
        return all((item['article_id'], item['revision_id'], item['space_id']) in current for item in passages)

    @api.model
    def _search_public(self, spaces, question, limit=3, *, previous=None):
        """
        Find the chunks that best answer ``question`` in spaces open for public answers.

        Only current published revisions count; articles marked not for public answers and
        spaces that are not open are skipped at query time, so closing a space takes effect
        on the next question.

        :param spaces: candidate spaces, usually those selected on an AI agent
        :return: list of passage dicts, best first, each with ``number`` starting at 1
        """
        spaces = spaces.sudo().filtered(lambda space: space.active and space.qing_ai_public)
        question = (question or '')[:600]
        topic = question_topic(question)
        if not topic and previous:
            topic = question_topic(previous)
        wanted = meaningful_terms(question)[:MAX_QUERY_TERMS]
        # A named policy subject must be present in every candidate. The visitor's actual
        # wording ranks matching passages without forcing colloquial words into the filter.
        if not spaces or (not topic and not wanted):
            return []
        expression = ' | '.join([*wanted, topic] if topic else wanted)
        candidate_expression = topic or expression
        self.env.flush_all()
        self.env.cr.execute(SQL("""
            SELECT chunk.id,
                   ts_rank_cd(to_tsvector('simple', coalesce(chunk.terms, '')), to_tsquery('simple', %s)) AS rank
            FROM qing_ai_knowledge_chunk AS chunk
            JOIN qing_knowledge_article AS article
              ON article.id = chunk.article_id AND article.published_revision_id = chunk.revision_id
            JOIN qing_knowledge_space AS space ON space.id = article.space_id
            WHERE article.lifecycle = 'published' AND space.qing_ai_public AND space.active
              AND article.access_mode != 'restricted'
              AND NOT EXISTS (
                  SELECT 1 FROM qing_knowledge_ancestor_rel lineage
                  JOIN qing_knowledge_article parent ON parent.id = lineage.ancestor_id
                  WHERE lineage.article_id = article.id
                    AND (parent.access_mode = 'restricted' OR parent.lifecycle != 'published')
              )
              AND chunk.space_id IN %s
              AND NOT EXISTS (SELECT 1 FROM qing_ai_knowledge_article_option AS option
                              WHERE option.article_id = article.id AND option.exclude)
              AND to_tsvector('simple', coalesce(chunk.terms, '')) @@ to_tsquery('simple', %s)
            ORDER BY rank DESC, chunk.id
            LIMIT %s
        """, expression, tuple(spaces.ids), candidate_expression, MAX_CANDIDATES))
        ranks = dict(self.env.cr.fetchall())
        scored = []
        wanted = set(wanted)
        for chunk in self.sudo().browse(list(ranks)):
            shared = len(wanted.intersection(chunk.terms.split()))
            coverage = shared / len(wanted) if wanted else 0.0
            title = chunk.heading.rsplit(' / ', 1)[-1] if chunk.heading else chunk.revision_id.title
            if not topic:
                exact_heading = len(wanted) == 1 and wanted == set(meaningful_terms(title))
                if not exact_heading and (shared < 2 or coverage < MIN_LEXICAL_COVERAGE):
                    continue
            heading_match = bool(topic and topic in topic_terms(title))
            score = coverage + min(ranks[chunk.id], 1.0) / 10 + 0.5 * heading_match
            scored.append((score, chunk))
        scored.sort(key=lambda item: (-item[0], item[1].id))
        passages = []
        for score, chunk in scored[:limit]:
            revision = chunk.revision_id
            passages.append({
                'number': len(passages) + 1, 'score': round(score, 3),
                'article_id': chunk.article_id.id, 'space_id': chunk.space_id.id, 'revision_id': revision.id,
                'article_uuid': chunk.article_id.uuid, 'revision_uuid': revision.uuid, 'section': chunk.sequence,
                'title': revision.title, 'heading': chunk.heading or '', 'text': chunk.content,
            })
        return passages

    article_id = fields.Many2one('qing.knowledge.article', required=True, ondelete='cascade', index=True)
    company_id = fields.Many2one('res.company', required=True, index=True)
    content = fields.Text(required=True)
    heading = fields.Char()
    revision_id = fields.Many2one('qing.knowledge.revision', required=True, ondelete='cascade', index=True)
    sequence = fields.Integer(default=0)
    space_id = fields.Many2one('qing.knowledge.space', required=True, ondelete='cascade', index=True)
    terms = fields.Text()
