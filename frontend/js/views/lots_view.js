window.OALots = {
  props: ["refreshKey"],
  data() { return { rows: [], err: "", loading: false, filter: "", check: null, checkErr: "" }; },
  computed: {
    filtered() {
      const q = this.filter.trim().toLowerCase();
      if (!q) return this.rows;
      return this.rows.filter((r) => JSON.stringify(r).toLowerCase().includes(q));
    }
  },
  watch: { refreshKey() { this.load(); } },
  async mounted() { await this.load(); },
  methods: {
    async load() {
      this.loading = true;
      try { this.rows = await OAApi.lots(); this.err = ""; }
      catch (e) { this.err = e.message; }
      finally { this.loading = false; }
    },
    async checkLot(row) {
      this.checkErr = ""; this.check = null;
      try { this.check = await OAApi.lotCertCheck(row.id); }
      catch (e) { this.checkErr = e.message; }
    },
    rowClass(row) {
      const s = row.status;
      if (s === "sealed" || s === "locked" || s === "posted" || s === "released") return "row-ok";
      if (s === "draft" || s === "open" || s === "running") return "row-warn";
      if (s === "rejected" || s === "voided") return "row-bad";
      return "";
    }
  },
  template: `
  <div class="view-lots">
    <div class="view-head">
      <h2 class="section-title">矿批台账</h2>
      <input class="filter-input" v-model="filter" placeholder="筛选关键字…" />
    </div>
    <div class="msg err" v-if="err">{{ err }}</div>
    <p class="hint" v-if="loading">加载中…</p>
    <div class="table-wrap" v-else>
      <table class="data-table">
        <thead><tr><th>code</th><th>mine_name</th><th>ore_kind</th><th>gross_tonnes</th><th>status</th><th>证线勾对</th></tr></thead>
        <tbody>
          <tr v-for="row in filtered" :key="row.id" :class="rowClass(row)">
            <td>{{ row.code }}</td><td>{{ row.mine_name }}</td><td>{{ row.ore_kind }}</td><td>{{ row.gross_tonnes }}</td><td>{{ row.status }}</td>
            <td><button type="button" class="btn ghost mini" @click="checkLot(row)">勾对</button></td>
          </tr>
        </tbody>
      </table>
      <p class="foot" v-if="!filtered.length">暂无记录。</p>
      <p class="foot">共 {{ filtered.length }} 条 · 接口 /api/lots</p>
    </div>
    <div class="panel" v-if="check">
      <h3>证线勾对 · {{ check.lot_code }}</h3>
      <p class="muted">
        正式证：{{ check.official_cert ? check.official_cert.code : '无正式证（缺口）' }} ·
        交割单：{{ check.settle ? check.settle.code : '—' }} ·
        放行条：{{ check.release ? check.release.code : '—' }}
      </p>
      <p class="muted">同批矿号对齐：{{ check.same_batch_aligned ? '是（可发运）' : '否（无仅为绿灯）' }}</p>
      <p class="msg err" v-if="check.note && check.cert_status === 'missing'">证号缺口说明：{{ check.note }}</p>
    </div>
    <div class="msg err" v-if="checkErr">{{ checkErr }}</div>
    <section class="panel help">
      <h3>业务提示</h3>
      <p>无正式品位证禁止发运放行；证册正式位与发运队列须同批矿号对齐，借库证不算本批证。</p>
      <p>扣湿锁定后方可交割；交割回写且本批有正式证后方可发运放行。</p>
    </section>
  </div>`
};
