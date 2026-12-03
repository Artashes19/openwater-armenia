import React, { useState } from 'react';
import { UI_TEXT, type Lang } from '../i18n';
import type { AgentResponse, DemoQuestion } from '../types';

export interface ChatTurn {
  id: string;
  question: string;
  response?: AgentResponse;
  error?: string;
  pending?: boolean;
}

interface ChatPanelProps {
  lang: Lang;
  chatMode: 'pinned' | 'floating' | 'closed';
  onTogglePin: () => void;
  onClose: () => void;
  demoQuestions: DemoQuestion[];
  turns: ChatTurn[];
  busy: boolean;
  onAsk: (question: string) => void;
  onSelectFeature: (id: string) => void;
  featureName: (id: string) => string;
}

export const ChatPanel: React.FC<ChatPanelProps> = ({
  lang,
  chatMode,
  onTogglePin,
  onClose,
  demoQuestions,
  turns,
  busy,
  onAsk,
  onSelectFeature,
  featureName,
}) => {
  const t = UI_TEXT[lang];
  const [question, setQuestion] = useState('');

  const submit = () => {
    const cleaned = question.trim();
    if (!cleaned || busy) return;
    onAsk(cleaned);
    setQuestion('');
  };

  return (
    <aside id="sidebar-right" aria-label="Ask the map">
      <div id="chat-bar">
        <span className="chat-title">{t.askMap}</span>
        <button
          id="chat-pin"
          type="button"
          className="icon-button"
          aria-pressed={chatMode === 'pinned'}
          onClick={onTogglePin}
        >
          {chatMode === 'pinned' ? t.pinned : t.floating}
        </button>
        <button
          id="chat-close"
          type="button"
          className="icon-button"
          aria-label="Close chat"
          onClick={onClose}
        >
          ×
        </button>
      </div>

      <section className="panel chat-input-panel">
        <textarea
          id="question"
          rows={3}
          value={question}
          onChange={(e) => setQuestion(e.target.value)}
          placeholder={t.askPlaceholder}
          onKeyDown={(e) => {
            if ((e.metaKey || e.ctrlKey) && e.key === 'Enter') {
              e.preventDefault();
              submit();
            }
          }}
        />
        <button
          id="ask-button"
          type="button"
          className="primary-btn"
          disabled={busy || !question.trim()}
          onClick={submit}
        >
          {busy ? t.asking : t.askBtn}
        </button>

        <details id="demo-questions-wrapper" open={turns.length === 0}>
          <summary>{t.demoQuestions} ({demoQuestions.length})</summary>
          <div id="demo-questions">
            {demoQuestions.map((dq) => (
              <button
                key={dq.id}
                type="button"
                className="demo-question"
                disabled={busy}
                onClick={() => {
                  setQuestion(dq.question);
                  onAsk(dq.question);
                }}
              >
                {dq.question}
              </button>
            ))}
          </div>
        </details>
      </section>

      <section className="panel" id="answer-panel">
        {turns.length === 0 && (
          <p className="muted small">
            {lang === 'hy'
              ? 'Ընտրեք օրինակ հարց կամ գրեք ձեր հարցը։ Բոլոր թվային տվյալները հաստատվում են PostGIS գործիքներով։'
              : 'Pick an example question or ask anything about Armenia’s rivers, reservoirs, losses, permits, or Yerevan cutoff risks. All numbers are verified against deterministic tools.'}
          </p>
        )}

        {turns.map((turn) => (
          <article key={turn.id} className="chat-turn">
            <div className="turn-question">{turn.question}</div>
            {turn.pending && <p className="muted small">{t.asking}</p>}
            {turn.error && <p className="error small">{turn.error}</p>}
            {turn.response && (
              <AnswerBlock
                response={turn.response}
                lang={lang}
                onSelectFeature={onSelectFeature}
                featureName={featureName}
              />
            )}
          </article>
        ))}
      </section>
    </aside>
  );
};

const AnswerBlock: React.FC<{
  response: AgentResponse;
  lang: Lang;
  onSelectFeature: (id: string) => void;
  featureName: (id: string) => string;
}> = ({ response, lang, onSelectFeature, featureName }) => {
  const t = UI_TEXT[lang];
  const g = response.grounding;

  return (
    <div className="answer-block">
      <div className="meta small muted">
        <span className={`badge badge-status-${response.answer_status}`}>
          {response.answer_status}
        </span>{' '}
        {g.validated_claims}/{g.submitted_claims} {t.claimsVerified} · {response.tool_call_count}{' '}
        tools · {(response.latency_ms / 1000).toFixed(1)}s · {response.model}
      </div>

      <div className="answer">{response.answer}</div>

      {response.warnings.length > 0 && (
        <div className="warnings">
          <strong>Warnings</strong>
          <ul>
            {response.warnings.map((w, idx) => (
              <li key={idx}>{w}</li>
            ))}
          </ul>
        </div>
      )}

      {response.analysis_and_hypotheses && response.analysis_and_hypotheses.length > 0 && (
        <div className="hypothesis-box">
          <h3>{t.hypotheses}</h3>
          <ul>
            {response.analysis_and_hypotheses.map((item, idx) => (
              <li key={idx}>{item}</li>
            ))}
          </ul>
        </div>
      )}

      {response.claims.length > 0 && (
        <details open={response.claims.length <= 5}>
          <summary className="section-summary">
            {t.verifiedFacts} ({response.claims.length})
          </summary>
          <ul className="evidence">
            {response.claims.map((c) => (
              <li key={c.fact_id}>
                <span>{c.statement}</span>
                <span className="source-refs">
                  <code>
                    {c.value} {c.unit}
                  </code>{' '}
                  · {c.tool}
                  {c.date ? ` · ${c.date}` : ''}
                </span>
              </li>
            ))}
          </ul>
        </details>
      )}

      {response.evidence.length > 0 && (
        <>
          <h3>{t.evidence}</h3>
          <ul className="evidence">
            {response.evidence.map((ev, idx) => (
              <li key={idx}>
                {ev.statement}
                {ev.feature_ids.length > 0 && (
                  <span className="source-refs">
                    {ev.feature_ids.slice(0, 6).map((fid) => (
                      <button
                        key={fid}
                        type="button"
                        className="link-button"
                        onClick={() => onSelectFeature(fid)}
                      >
                        {featureName(fid)}
                      </button>
                    ))}
                  </span>
                )}
              </li>
            ))}
          </ul>
        </>
      )}

      {response.data_gaps.length > 0 && (
        <>
          <h3>{t.dataGaps}</h3>
          <ul className="limitations">
            {response.data_gaps.map((gap, idx) => (
              <li key={idx}>
                <strong>{gap.requested_data}:</strong> {gap.reason}
              </li>
            ))}
          </ul>
        </>
      )}

      {response.limitations.length > 0 && (
        <>
          <h3>{t.limitations}</h3>
          <ul className="limitations">
            {response.limitations.map((lim, idx) => (
              <li key={idx}>{lim}</li>
            ))}
          </ul>
        </>
      )}

      {response.operations.length > 0 && (
        <details>
          <summary className="section-summary">
            {t.operations} ({response.operations.length})
          </summary>
          <ul className="operations small muted">
            {response.operations.map((op, idx) => (
              <li key={idx}>{op}</li>
            ))}
          </ul>
        </details>
      )}

      {response.sources.length > 0 && (
        <>
          <h3>{t.sources}</h3>
          <ul className="sources small">
            {response.sources.map((src) => (
              <li key={src.id}>
                <span className={`badge badge-${src.status}`}>{src.status}</span>{' '}
                <a href={src.url} target="_blank" rel="noreferrer">
                  {src.name}
                </a>{' '}
                <span className="muted">({src.organization})</span>
              </li>
            ))}
          </ul>
        </>
      )}
    </div>
  );
};
