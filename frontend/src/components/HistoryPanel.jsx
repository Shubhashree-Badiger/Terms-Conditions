import React from "react";

export default function HistoryPanel({ history, onSelect, onClear }) {
  if (!history || history.length === 0) return null;

  return (
    <div className="history-section">
      <h2>
        🕒 Recent documents
        <button className="history-clear" onClick={onClear} title="Clear history">
          Clear all
        </button>
      </h2>
      <div className="history-list">
        {history.map((item) => (
          <div
            key={item.document_id}
            className="history-item"
            onClick={() => onSelect(item)}
            title="Click to reload results"
          >
            <span className="history-icon">📄</span>
            <div className="history-info">
              <div className="history-name">{item.filename}</div>
              <div className="history-meta">
                {item.date} · {item.total_clauses} clauses
              </div>
            </div>
            <div className="history-badges">
              {item.high > 0 && (
                <span className="history-risk-badge history-badge-high">
                  {item.high} HIGH
                </span>
              )}
              {item.medium > 0 && (
                <span className="history-risk-badge history-badge-medium">
                  {item.medium} MED
                </span>
              )}
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}
