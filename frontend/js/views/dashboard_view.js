window.OADashboard = {
  props: ["refreshKey"],
  data() { return { d: null, err: "" }; },
  watch: { refreshKey() { this.load(); } },
  async mounted() { await this.load(); },
  methods: {
    async load() {
      try { this.d = await OAApi.dashboard(); this.err = ""; }
      catch (e) { this.err = e.message; }
    },
    gateRowClass(row) {
      if (row.cert_status === "missing") return "row-bad";
      if (row.dispatchable) return "row-ok";
      return "row-warn";
    },
  },
  template: `
  <div class="view-dashboard">
    <h2 class="section-title">化验交割总览</h2>
    <div class="msg err" v-if="err">{{ err }}</div>
    <p class="msg warn" v-if="d && d.dispatch && d.dispatch.uncertified_queued">
      {{ d.dispatch.gate }}：{{ d.dispatch.uncertified_queued }} 个矿批已交割但无正式品位证，列入「无证待证」，禁发运绿灯。
    </p>
    <div class="grid-cards" v-if="d">
      <div class="stat" v-for="(v,k) in statMap" :key="k"><div class="k">{{ k }}</div><div class="v">{{ v }}</div></div>
    </div>
    <div class="panel" v-if="d && d.dispatch">
      <h3>发运证线闸 · 账实同票</h3>
      <p class="muted">{{ d.dispatch.note }}。绿灯总数 {{ d.dispatch.green_total }}；无证待证 {{ d.dispatch.uncertified_queued }}。</p>
      <div class="table-wrap">
        <table class="data-table">
          <thead><tr><th>矿批号</th><th>矿批态</th><th>正式证</th><th>交割单</th><th>放行条</th><th>可发运</th></tr></thead>
          <tbody>
            <tr v-for="row in d.dispatch.queue" :key="row.lot_id" :class="gateRowClass(row)">
              <td>{{ row.lot_code }}</td>
              <td>{{ row.lot_status }}</td>
              <td><span class="badge" :class="row.cert_status === 'missing' ? 'gap' : 'ok'">{{ row.cert_code || '无正式证' }}</span></td>
              <td>{{ row.settle_code || '—' }}</td>
              <td>{{ row.release_code || '—' }}</td>
              <td>{{ row.dispatchable ? '绿灯' : (row.cert_status === 'missing' ? '无证待证' : '待交割') }}</td>
            </tr>
          </tbody>
        </table>
        <p class="foot">绿灯名单：{{ d.dispatch.green_lot_codes.join('、') || '无' }}</p>
      </div>
    </div>
    <div class="panel" v-if="d">
      <h3>业务骨架</h3>
      <p>{{ d.skeleton }}</p>
      <h3>H3 备择写路径</h3>
      <ul><li v-for="(h,i) in d.h3_candidates" :key="i">{{ h }}</li></ul>
      <h3>矿批状态分布</h3>
      <div class="grid-cards">
        <div class="stat" v-for="(v,k) in d.lots_by_status" :key="k">
          <div class="k">{{ k }}</div><div class="v">{{ v }}</div>
        </div>
      </div>
    </div>
  </div>`,
  computed: {
    statMap() {
      if (!this.d) return {};
      const d = this.d;
      return {
        "矿山": d.mines,
        "矿批": d.ore_lots,
        "已封样": d.samples_sealed,
        "待封样": d.samples_draft,
        "正式证": d.official_grade_certs,
        "扣湿锁定": d.moisture_locked,
        "交割回写": d.settle_posted,
        "发运放行": d.ship_released,
        "在检批次": d.assay_running,
        "开放退样": d.open_rejects,
        "化验台": d.lab_benches,
      };
    },
  },
};
