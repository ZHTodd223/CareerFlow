<script setup lang="ts">
import { computed } from 'vue'
import type { ResumeSnapshot } from '@/types/resume'
import { formatResumeDateTime } from '@/lib/resume'

const props = defineProps<{ snapshot: ResumeSnapshot }>()

const joined = (values: string[]) => (values.length ? values.join('、') : '未填写')
const name = computed(() => props.snapshot.profile.name.value || '未填写')
</script>

<template>
  <div class="resume-snapshot">
    <div class="snapshot-meta">
      <span>确认时间：{{ formatResumeDateTime(snapshot.confirmed_at) }}</span>
      <span v-if="snapshot.user_fields.length" class="snapshot-user-note">含 {{ snapshot.user_fields.length }} 个用户修改 / 补充字段</span>
    </div>

    <section class="snapshot-section">
      <h3>基本信息</h3>
      <dl class="snapshot-dl">
        <div><dt>姓名</dt><dd>{{ name }}</dd></div>
        <div><dt>求职方向</dt><dd>{{ joined(snapshot.preferences.target_roles) }}</dd></div>
        <div><dt>意向城市</dt><dd>{{ joined(snapshot.preferences.target_cities) }}</dd></div>
        <div><dt>到岗时间</dt><dd>{{ snapshot.preferences.availability || '未填写' }}</dd></div>
      </dl>
    </section>

    <section class="snapshot-section">
      <h3>教育经历</h3>
      <dl class="snapshot-dl">
        <div><dt>学校</dt><dd>{{ snapshot.profile.school.value || '未填写' }}</dd></div>
        <div><dt>专业</dt><dd>{{ snapshot.profile.major.value || '未填写' }}</dd></div>
        <div><dt>年级 / 学历信息</dt><dd>{{ snapshot.profile.grade.value || '未填写' }}</dd></div>
      </dl>
    </section>

    <section class="snapshot-section">
      <h3>专业技能</h3>
      <div v-if="snapshot.profile.skills.length" class="snapshot-tags">
        <span v-for="(skill, index) in snapshot.profile.skills" :key="`${skill.name}-${index}`">{{ skill.name }}</span>
      </div>
      <p v-else class="snapshot-empty">未填写</p>
    </section>

    <section class="snapshot-section">
      <h3>项目经历</h3>
      <div v-if="snapshot.profile.projects.length" class="snapshot-projects">
        <article v-for="(project, index) in snapshot.profile.projects" :key="`${project.name}-${index}`">
          <h4>{{ project.name }}</h4>
          <p v-if="project.tech_stack.length" class="snapshot-tech">{{ project.tech_stack.join(' · ') }}</p>
          <p v-if="project.description" class="snapshot-desc">{{ project.description }}</p>
        </article>
      </div>
      <p v-else class="snapshot-empty">未填写</p>
    </section>

    <section class="snapshot-section">
      <h3>其他经历</h3>
      <dl class="snapshot-dl">
        <div><dt>工作年限</dt><dd>{{ snapshot.profile.work_experience_years.value || '未填写' }}</dd></div>
      </dl>
      <p class="snapshot-footnote">当前数据模型不包含更多工作、实习或证书条目；未知信息保持未填写。</p>
    </section>
  </div>
</template>

<style scoped>
.resume-snapshot {
  display: grid;
  gap: 14px;
}
.snapshot-meta {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  color: #686c83;
  font-size: 11.5px;
}
.snapshot-user-note {
  padding: 3px 8px;
  border-radius: 999px;
  background: #eef0ff;
  color: #5459d9;
}
.snapshot-section {
  padding: 13px 14px;
  border: 1px solid #eceef6;
  border-radius: 11px;
  background: #fafbfe;
}
.snapshot-section h3 {
  margin: 0 0 10px;
  color: #242438;
  font-size: 12.5px;
  font-weight: 600;
}
.snapshot-dl {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 9px 18px;
  margin: 0;
}
.snapshot-dl div { min-width: 0; }
.snapshot-dl dt {
  margin: 0 0 2px;
  color: #7d8198;
  font-size: 10.5px;
}
.snapshot-dl dd {
  margin: 0;
  overflow-wrap: anywhere;
  color: #303148;
  font-size: 12.5px;
  line-height: 1.55;
}
.snapshot-tags {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}
.snapshot-tags span {
  padding: 4px 9px;
  border: 1px solid #e0e3fb;
  border-radius: 6px;
  background: #eef0ff;
  color: #5055c9;
  font-size: 11.5px;
}
.snapshot-projects { display: grid; gap: 10px; }
.snapshot-projects article {
  padding: 9px 10px;
  border-radius: 8px;
  background: #ffffff;
  border: 1px solid #e9ebf4;
}
.snapshot-projects h4 { margin: 0; font-size: 12.5px; font-weight: 600; color: #2d2e44; }
.snapshot-tech { margin: 4px 0 0; color: #565acc; font-size: 11px; }
.snapshot-desc { margin: 4px 0 0; color: #5f637a; font-size: 12px; line-height: 1.65; white-space: pre-wrap; }
.snapshot-empty { margin: 0; color: #8a8ea4; font-size: 12px; }
.snapshot-footnote { margin: 8px 0 0; color: #8a8ea4; font-size: 11px; line-height: 1.6; }

@media (max-width: 520px) {
  .snapshot-dl { grid-template-columns: 1fr; }
}
</style>
