export const imbalanceView = `
<section class="view imbalance" v-if="tab===4">
  <header class="view-head"><h2>偏差考核</h2><p class="muted">草案试算与正式罚没入账</p></header>
  <div class="meter-gate" :class="meterGateTone" v-if="meterGate">
    <span class="pill">表计遥测空桩</span>
    <span v-if="meterGate.connected">接通：实测 {{ meterGate.date }}</span>
    <span v-else-if="meterGate.source==='cache'">接通：假通（缓存遥测，不可实测）</span>
    <span v-else>接通：断流（无同交易日实测）</span>
    <code>{{ meterGate.source }}</code>
  </div>
  <form class="inline-form" v-if="canDispatch" @submit.prevent="assessFormal">
    <select v-model.number="imbForm.period_id" @change="loadMeterGate(imbForm.period_id)">
      <option v-for="p in periods" :key="p.id" :value="p.id">{{ p.trade_date }} {{p.period_code}}</option>
    </select>
    <input v-model.number="imbForm.assessed_mwh" type="number" step="0.01" placeholder="偏差电量"/>
    <input v-model.number="imbForm.penalty_yuan" type="number" step="0.01" placeholder="考核金额"/>
    <button class="btn warn" :disabled="!meterFormalReady">正式考核入账</button>
  </form>
  <p class="muted" v-if="canDispatch && !meterFormalReady">
    表计遥测断流：正式考核须待同交易日实测接通，禁以缓存或昨日遥测顶替。
  </p>
  <table class="data-table">
    <thead><tr><th>时段</th><th>考核日期</th><th>偏差MWh</th><th>金额</th><th>性质</th><th>遥测源</th><th>时间</th></tr></thead>
    <tbody>
      <tr v-for="a in imbalanceRows" :key="a.id" :class="a.assessment_kind">
        <td>{{ a.period_code }}</td><td>{{ a.telemetry_date || '—' }}</td>
        <td class="num">{{ a.assessed_mwh }}</td><td class="num">{{ a.penalty_yuan }}</td>
        <td>{{ a.assessment_kind }}</td><td>{{ a.telemetry_source || '手工' }}</td>
        <td>{{ a.created_at }}</td>
      </tr>
    </tbody>
  </table>
</section>`;
