(function () {
  var style = getComputedStyle(document.documentElement);
  var accent = style.getPropertyValue('--accent').trim();
  var accent2 = style.getPropertyValue('--accent2').trim();
  var ink = style.getPropertyValue('--ink').trim();
  var muted = style.getPropertyValue('--muted').trim();
  var rule = style.getPropertyValue('--rule').trim();
  var bg2 = style.getPropertyValue('--bg2').trim();
  var fontFamily = "'Bricolage Grotesque', 'Microsoft YaHei', 'PingFang SC', sans-serif";

  var baseText = { fontFamily: fontFamily, color: ink };

  // ---------- Mermaid ----------
  if (window.mermaid) {
    mermaid.initialize({
      startOnLoad: true,
      theme: 'neutral',
      securityLevel: 'loose',
      themeVariables: {
        fontFamily: fontFamily,
        primaryColor: bg2,
        primaryTextColor: ink,
        primaryBorderColor: rule,
        lineColor: muted,
        secondaryColor: bg2,
        tertiaryColor: bg2
      }
    });
  }

  function barH(el, categories, values, unit, emphasizeFirst) {
    var chart = echarts.init(el, null, { renderer: 'svg' });
    chart.setOption({
      animation: false,
      textStyle: baseText,
      tooltip: {
        appendToBody: true,
        trigger: 'axis',
        axisPointer: { type: 'shadow' },
        formatter: function (p) {
          var d = p[0];
          return d.name + '<br/>' + d.value + ' ' + unit;
        }
      },
      grid: { left: 232, right: 76, top: 16, bottom: 24 },
      xAxis: {
        type: 'value',
        splitLine: { lineStyle: { color: rule } },
        axisLine: { show: false },
        axisTick: { show: false },
        axisLabel: { color: muted, fontSize: 11 }
      },
      yAxis: {
        type: 'category',
        inverse: true,
        data: categories,
        axisLine: { show: false },
        axisTick: { show: false },
        axisLabel: {
          color: ink,
          fontSize: 11,
          fontFamily: "'Geist Mono', Consolas, monospace"
        }
      },
      series: [{
        type: 'bar',
        data: values.map(function (v, i) {
          return {
            value: v,
            itemStyle: {
              color: (emphasizeFirst && i === 0) ? accent : accent2,
              borderRadius: [0, 2, 2, 0]
            }
          };
        }),
        barWidth: '58%',
        label: {
          show: true,
          position: 'right',
          color: muted,
          fontSize: 11,
          fontFamily: "'Geist Mono', Consolas, monospace",
          formatter: function (p) { return p.value; }
        }
      }]
    });
    window.addEventListener('resize', function () { chart.resize(); });
    return chart;
  }

  // ---------- 图 1 代码规模 ----------
  barH(
    document.getElementById('chart-scale'),
    ['src/core', 'scripts', 'tests', 'src/ai', 'src/app', 'src/tools', 'src/agents', 'monitor', 'src/research', 'src/utils'],
    [93973, 65589, 54548, 13478, 12836, 9025, 5896, 4622, 3674, 874],
    '行', true
  );

  // ---------- 图 3 最长函数 ----------
  barH(
    document.getElementById('chart-func'),
    ['EnhancedPL5Predictor.predict', 'predict_position', 'task_final_prediction', 'apply_suggestion', 'extract_all_features', 'task_train', 'run_full_pipeline', 'task_feedback_learning', 'task_send_report', 'task_direction_admission_shadow'],
    [1185, 743, 642, 565, 546, 537, 411, 410, 332, 331],
    '行', true
  );

  // ---------- 图 5 日志文件 ----------
  barH(
    document.getElementById('chart-log'),
    ['fusion_2026-11-02', 'fusion_2026-11-04', 'fusion_2026-11-07', 'fusion_2026-11-08', 'system.log.20260923'],
    [157.1, 146.2, 146.0, 129.6, 109.8],
    'MB', true
  );

  // ---------- 图 6 磁盘占用 ----------
  barH(
    document.getElementById('chart-disk'),
    ['venv_tf', 'logs', 'venv', 'backups', 'models', '_archive'],
    [1.66, 1.45, 0.85, 0.15, 0.13, 0.05],
    'GB', true
  );

  // ---------- 图 7 六维评分 ----------
  var radarEl = document.getElementById('chart-radar');
  if (radarEl) {
    var radar = echarts.init(radarEl, null, { renderer: 'svg' });
    radar.setOption({
      animation: false,
      textStyle: baseText,
      tooltip: { appendToBody: true, trigger: 'item' },
      radar: {
        indicator: [
          { name: '架构分层', max: 10 },
          { name: '可维护性', max: 10 },
          { name: '性能效率', max: 10 },
          { name: '可观测性', max: 10 },
          { name: '测试保障', max: 10 },
          { name: '工程卫生', max: 10 }
        ],
        radius: '66%',
        center: ['50%', '54%'],
        axisName: { color: ink, fontSize: 12, fontFamily: fontFamily },
        splitLine: { lineStyle: { color: rule } },
        splitArea: { show: false },
        axisLine: { lineStyle: { color: rule } }
      },
      series: [{
        type: 'radar',
        symbolSize: 5,
        lineStyle: { color: accent, width: 2 },
        itemStyle: { color: accent },
        areaStyle: { color: accent, opacity: 0.12 },
        label: {
          show: true,
          color: muted,
          fontSize: 11,
          fontFamily: "'Geist Mono', Consolas, monospace"
        },
        data: [{
          value: [6.5, 5.5, 5.0, 8.0, 6.5, 4.5],
          name: '当前状态'
        }]
      }]
    });
    window.addEventListener('resize', function () { radar.resize(); });
  }
})();
