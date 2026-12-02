export const stubsView = `
<section class="view stubs" v-if="tab===8">
  <header class="view-head"><h2>外部桥接空桩</h2><p class="muted">表计遥测空桩 · CIM 拓扑未接入</p></header>
  <div class="stub-panels">
    <article class="stub-card">
      <h3>表计遥测空桩（SCADA）</h3>
      <p>拉取现场表计数据将用于偏差校核，当前返回 501；断流时正式考核禁以缓存或昨日遥测顶替。</p>
      <button class="btn" v-if="canDispatch" @click="tryScada">试拉表计</button>
      <div class="meter-gate" :class="meterGateTone" v-if="meterGate">
        <span class="pill">遥测{{ meterGate.connected ? '接通' : '断流' }}</span>
        <span v-if="meterGate.connected">实测 {{ meterGate.date }}</span>
        <span v-else-if="meterGate.source==='cache'">缓存遥测（假通，非实测）</span>
        <span v-else>无同交易日实测</span>
        <code>{{ meterGate.source }}</code>
      </div>
      <form class="inline-form" v-if="canDispatch" @submit.prevent="ingestMeter">
        <input v-model="meterForm.meter_id" placeholder="表计号"/>
        <input v-model.number="meterForm.energy_mwh" type="number" step="0.01" placeholder="实测MWh"/>
        <button class="btn accent">接入实测</button>
      </form>
      <p class="err" v-if="stubErr">{{ stubErr }}</p>
    </article>
    <article class="stub-card">
      <h3>CIM 拓扑桥</h3>
      <p>电网节点与断面阻塞模型同步留空，查询返回 501。</p>
      <button class="btn" v-if="canDispatch" @click="tryCim">查询拓扑</button>
    </article>
  </div>
</section>`;
