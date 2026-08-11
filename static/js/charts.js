/* charts.js — Plotly chart helpers for timing bars and confidence charts */
/* Used by: task_monitor.html (timing bar, confidence bars), trust.html (trend chart) */

function renderTimingBar(containerId, timings, compact = false) {
  const container = document.getElementById(containerId);
  if (!container || !timings) return;

  const stageLabels = {
    'clarify': '❓ 澄清', 'planning': '📋 规划', 'code_dev': '💻 编码',
    'unit_test': '🧪 单测', 'static_scan': '🔍 扫描', 'code_review': '👀 评审',
    'arbitration': '⚖️ 仲裁', 'correction': '✋ 修正', 'doc_package': '📦 交付'
  };

  const entries = Object.entries(timings).filter(([k]) => k !== 'parallel');
  if (!entries.length) return;

  const labels = entries.map(([k]) => stageLabels[k] || k);
  const values = entries.map(([,v]) => v);

  const data = [{
    type: 'bar',
    x: labels,
    y: values,
    marker: {
      color: values.map(v => v > 10 ? '#ef4444' : v > 5 ? '#f59e0b' : '#6366f1'),
      cornerradius: 4,
    },
    text: values.map(v => v.toFixed(1) + 's'),
    textposition: 'outside',
    hovertemplate: '%{x}: %{y:.2f}s<extra></extra>',
  }];

  const layout = {
    margin: { t: 10, r: 20, b: compact ? 50 : 60, l: compact ? 50 : 60 },
    height: compact ? 200 : 320,
    paper_bgcolor: 'rgba(0,0,0,0)',
    plot_bgcolor: 'rgba(0,0,0,0)',
    font: { size: compact ? 11 : 13, color: '#64748b' },
    xaxis: { tickangle: compact ? -30 : 0 },
    yaxis: { title: '秒', gridcolor: '#e2e8f0' },
    bargap: 0.4,
    showlegend: false,
  };

  Plotly.newPlot(containerId, data, layout, { responsive: true, displayModeBar: false });
}

function renderConfidenceBars(containerId, confidences) {
  const container = document.getElementById(containerId);
  if (!container || !confidences) return;

  const shortNames = {
    'planning_agent': '规划', 'code_dev_agent': '编码',
    'unit_test_agent': '单测', 'static_scan_agent': '扫描',
    'code_review_agent': '评审', 'arbitration_agent': '仲裁',
    'doc_gen_agent': '文档'
  };

  const entries = Object.entries(confidences);
  const labels = entries.map(([k]) => shortNames[k] || k.replace('_agent',''));
  const values = entries.map(([,v]) => v);

  const data = [{
    type: 'bar',
    x: labels,
    y: values,
    marker: {
      color: values.map(v => v >= 0.7 ? '#10b981' : v >= 0.5 ? '#f59e0b' : '#ef4444'),
      cornerradius: 3,
    },
    text: values.map(v => (v*100).toFixed(0)+'%'),
    textposition: 'outside',
    hovertemplate: '%{x}: %{y:.0%}<extra></extra>',
  }];

  const layout = {
    margin: { t: 10, r: 20, b: 60, l: 60 },
    height: 280,
    paper_bgcolor: 'rgba(0,0,0,0)',
    plot_bgcolor: 'rgba(0,0,0,0)',
    font: { size: 13, color: '#64748b' },
    yaxis: { range: [0, 1], tickformat: ',.0%', gridcolor: '#e2e8f0' },
    shapes: [{
      type: 'line', x0: -0.5, x1: labels.length - 0.5,
      y0: 0.7, y1: 0.7,
      line: { dash: 'dash', color: '#6366f1', width: 1.5 },
    }],
    showlegend: false,
  };

  Plotly.newPlot(containerId, data, layout, { responsive: true, displayModeBar: false });
}
