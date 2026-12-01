<template>
  <div ref="chart" class="analyst-chart"></div>
</template>

<script>
import * as echarts from "echarts";

export default {
  name: "AnalystChart",
  props: {
    spec: {
      type: Object,
      required: true,
    },
  },
  data() {
    return {
      chart: null,
      resizeHandler: null,
    };
  },
  watch: {
    spec: {
      deep: true,
      handler() {
        this.render();
      },
    },
  },
  mounted() {
    this.chart = echarts.init(this.$refs.chart, null, { renderer: "canvas" });
    this.render();
    this.resizeHandler = () => {
      if (this.chart) this.chart.resize();
    };
    window.addEventListener("resize", this.resizeHandler);
  },
  beforeDestroy() {
    if (this.resizeHandler) {
      window.removeEventListener("resize", this.resizeHandler);
      this.resizeHandler = null;
    }
    if (this.chart) {
      this.chart.dispose();
      this.chart = null;
    }
  },
  methods: {
    render() {
      if (!this.chart || !this.spec) return;
      try {
        this.chart.setOption(this.spec, true);
      } catch (err) {
        // 单个图表配置异常不应打断对话
        console.warn("ECharts setOption failed", err);
      }
    },
  },
};
</script>

<style scoped>
.analyst-chart {
  width: 100%;
  height: 300px;
  margin-top: 8px;
  border-radius: 8px;
  background: rgba(6, 22, 44, 0.55);
  border: 1px solid rgba(79, 163, 255, 0.16);
}
</style>
