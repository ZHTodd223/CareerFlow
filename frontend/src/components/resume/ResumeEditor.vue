<script setup lang="ts">
import { computed, ref } from 'vue'
import {
  FolderKanban,
  GraduationCap,
  Layers,
  Pencil,
  Plus,
  Save,
  Sparkles,
  Trash2,
  UserRound,
  Wrench,
  X,
} from 'lucide-vue-next'
import { Button } from '@/components/ui/button'
import type {
  EvidenceSelection,
  EvidenceStatus,
  JobPreferences,
  ProjectExperience,
  ResumeDraft,
  ResumeProfile,
  ResumeTabKey,
} from '@/types/resume'
import {
  SCALAR_FIELD_LABELS,
  evidenceStatus,
  selectionForField,
  selectionForPreference,
  selectionForProject,
  selectionForSkill,
} from '@/lib/resume'
import ResumeSourceBadge from './ResumeSourceBadge.vue'

const props = defineProps<{
  draft: ResumeDraft
  editing: boolean
  busy?: boolean
  selectedKey?: string | null
  hasActiveVersion: boolean
}>()
const emit = defineEmits<{
  'select-evidence': [selection: EvidenceSelection]
  'start-edit': []
  'cancel-edit': []
  'save-edit': []
}>()

const profile = defineModel<ResumeProfile>('profile', { required: true })
const preferences = defineModel<JobPreferences>('preferences', { required: true })

const tabs: Array<{ key: ResumeTabKey; label: string; icon: typeof UserRound }> = [
  { key: 'basic', label: '基本信息', icon: UserRound },
  { key: 'education', label: '教育经历', icon: GraduationCap },
  { key: 'skills', label: '专业技能', icon: Wrench },
  { key: 'projects', label: '项目经历', icon: FolderKanban },
  { key: 'other', label: '其他经历', icon: Layers },
]
const activeTab = ref<ResumeTabKey>('basic')
const draftState = computed<'confirmed' | 'inactive' | 'pending'>(() => {
  if (props.draft.matches_active) return 'confirmed'
  if (props.hasActiveVersion) return 'inactive'
  return 'pending'
})
const draftStateLabel = computed(() => {
  if (draftState.value === 'confirmed') return '已确认'
  if (draftState.value === 'inactive') return '未生效草稿'
  return '待确认草稿'
})

const joined = (values: string[]) => (values.length ? values.join('、') : '未填写')

function scalarStatus(field: keyof Pick<ResumeProfile, 'name' | 'school' | 'major' | 'grade' | 'work_experience_years'>): EvidenceStatus {
  const fact = props.draft.profile[field]
  return evidenceStatus(props.draft, `profile.${field}`, fact.evidence, Boolean(fact.value.trim()))
}
function skillStatus(index: number): EvidenceStatus {
  const skill = props.draft.profile.skills[index]
  return evidenceStatus(
    props.draft,
    `profile.skills.${index}`,
    skill?.evidence ?? '',
    Boolean(skill?.name.trim()),
  )
}
function projectStatus(index: number): EvidenceStatus {
  const project = props.draft.profile.projects[index]
  return evidenceStatus(
    props.draft,
    `profile.projects.${index}`,
    project?.evidence ?? '',
    Boolean(project?.name.trim()),
  )
}
function preferenceStatus(field: 'target_roles' | 'target_cities' | 'availability'): EvidenceStatus {
  const value = props.draft.preferences[field]
  const hasValue = Array.isArray(value) ? value.length > 0 : Boolean(String(value).trim())
  return evidenceStatus(
    props.draft,
    `preferences.${field}`,
    props.draft.preferences.evidence[field] ?? '',
    hasValue,
  )
}

function selectScalar(field: 'name' | 'school' | 'major' | 'grade' | 'work_experience_years'): void {
  emit('select-evidence', selectionForField(props.draft, field, field === 'work_experience_years' ? 'other' : field === 'school' || field === 'major' || field === 'grade' ? 'education' : 'basic'))
}
function selectPreference(field: 'target_roles' | 'target_cities' | 'availability'): void {
  emit('select-evidence', selectionForPreference(props.draft, field))
}
function selectSkill(index: number): void {
  emit('select-evidence', selectionForSkill(props.draft, index))
}
function selectProject(index: number): void {
  emit('select-evidence', selectionForProject(props.draft, index))
}
function selectConflict(conflictIndex: number, statementIndex: number): void {
  const conflict = props.draft.profile.conflicts[conflictIndex]
  const statement = conflict?.statements[statementIndex]
  if (!conflict || !statement) return
  emit('select-evidence', {
    key: `profile.conflicts.${conflictIndex}.statements.${statementIndex}`,
    label: `${SCALAR_FIELD_LABELS[conflict.field] ?? conflict.field} · 原文说法`,
    path: `profile.conflicts.${conflictIndex}`,
    evidence: statement.evidence,
    status: statement.evidence.trim() ? 'extracted' : 'empty',
    tab: 'other',
  })
}
function selectIssue(index: number): void {
  const issue = props.draft.issues[index]
  if (!issue) return
  emit('select-evidence', {
    key: `issue.${index}`,
    label: '校验提示',
    path: issue.path,
    evidence: issue.evidence,
    status: issue.evidence.trim() ? 'extracted' : 'empty',
    tab: 'other',
  })
}

function addSkill(): void {
  profile.value.skills.push({ name: '', evidence: '' })
}
function removeSkill(index: number): void {
  profile.value.skills.splice(index, 1)
}
function addProject(): void {
  profile.value.projects.push({ name: '', description: '', tech_stack: [], evidence: '' })
}
function removeProject(index: number): void {
  profile.value.projects.splice(index, 1)
}
function splitList(raw: string): string[] {
  return raw
    .split(/[、,，;；\n]/)
    .map((item) => item.trim())
    .filter(Boolean)
}
function setTechStack(project: ProjectExperience, event: Event): void {
  project.tech_stack = splitList((event.target as HTMLInputElement).value)
}
function setPreferenceList(field: 'target_roles' | 'target_cities', event: Event): void {
  preferences.value[field] = splitList((event.target as HTMLInputElement).value)
}

const isSelected = (path: string) => props.selectedKey === path
const educationFields: Array<{ field: 'school' | 'major' | 'grade'; label: string; placeholder: string }> = [
  { field: 'school', label: '学校', placeholder: '如：青禾理工大学' },
  { field: 'major', label: '专业', placeholder: '如：计算机科学与技术' },
  { field: 'grade', label: '年级 / 学历信息', placeholder: '按原文填写；未知可留空' },
]
</script>

<template>
  <section class="resume-editor surface-card">
    <header class="editor-head">
      <div>
        <div class="editor-eyebrow">
          <span>结构化简历</span>
          <span class="draft-tag" :class="`is-${draftState}`">{{ draftStateLabel }}</span>
        </div>
        <h2>{{ draft.profile.name.value || '待完善的基本信息' }}</h2>
      </div>
      <div class="editor-actions">
        <template v-if="!editing">
          <Button variant="outline" size="sm" :disabled="busy" @click="emit('start-edit')">
            <Pencil :size="13" />编辑信息
          </Button>
        </template>
        <template v-else>
          <Button variant="ghost" size="sm" :disabled="busy" @click="emit('cancel-edit')">
            <X :size="13" />取消
          </Button>
          <Button size="sm" :disabled="busy" @click="emit('save-edit')">
            <Save :size="13" />{{ busy ? '保存中…' : '保存草稿' }}
          </Button>
        </template>
      </div>
    </header>

    <nav class="editor-tabs" role="tablist" aria-label="简历栏目">
      <button
        v-for="tab in tabs"
        :key="tab.key"
        type="button"
        role="tab"
        class="editor-tab"
        :class="{ 'is-active': activeTab === tab.key }"
        :aria-selected="activeTab === tab.key"
        @click="activeTab = tab.key"
      >
        <component :is="tab.icon" :size="13" :stroke-width="1.8" />
        <span>{{ tab.label }}</span>
        <span v-if="tab.key === 'skills' && profile.skills.length" class="tab-count">{{ profile.skills.length }}</span>
        <span v-if="tab.key === 'projects' && profile.projects.length" class="tab-count">{{ profile.projects.length }}</span>
        <span v-if="tab.key === 'other' && draft.issues.length" class="tab-count is-warn">{{ draft.issues.length }}</span>
      </button>
    </nav>

    <div class="editor-body">
      <!-- 基本信息 -->
      <div v-if="activeTab === 'basic'" class="tab-panel" role="tabpanel">
        <div class="panel-heading">
          <div><h3>基本信息</h3><p>只展示当前简历数据模型里的字段；未知项保持空白，不自动编造。</p></div>
        </div>
        <div class="form-grid two-col">
          <div v-if="!editing" class="field-card" :class="{ 'is-selected': isSelected('profile.name') }" role="button" tabindex="0" @click="selectScalar('name')" @keydown.enter.prevent="selectScalar('name')" @keydown.space.prevent="selectScalar('name')">
            <div class="field-label-row"><span>姓名</span><ResumeSourceBadge :status="scalarStatus('name')" /></div>
            <strong :class="{ 'is-placeholder': !profile.name.value }">{{ profile.name.value || '未填写' }}</strong>
          </div>
          <label v-else class="edit-field" :class="{ 'is-selected': isSelected('profile.name') }">
            <span class="field-label-row"><span>姓名</span><ResumeSourceBadge :status="scalarStatus('name')" /></span>
            <input v-model="profile.name.value" class="resume-input" type="text" placeholder="按实际信息填写" :disabled="busy" @focus="selectScalar('name')" />
          </label>

          <div v-if="!editing" class="field-card" :class="{ 'is-selected': isSelected('preferences.target_roles') }" role="button" tabindex="0" @click="selectPreference('target_roles')" @keydown.enter.prevent="selectPreference('target_roles')" @keydown.space.prevent="selectPreference('target_roles')">
            <div class="field-label-row"><span>求职方向</span><ResumeSourceBadge :status="preferenceStatus('target_roles')" /></div>
            <strong :class="{ 'is-placeholder': !preferences.target_roles.length }">{{ joined(preferences.target_roles) }}</strong>
          </div>
          <label v-else class="edit-field" :class="{ 'is-selected': isSelected('preferences.target_roles') }">
            <span class="field-label-row"><span>求职方向</span><ResumeSourceBadge :status="preferenceStatus('target_roles')" /></span>
            <input class="resume-input" type="text" :value="preferences.target_roles.join('、')" placeholder="多个方向用顿号或逗号分隔" :disabled="busy" @focus="selectPreference('target_roles')" @change="setPreferenceList('target_roles', $event)" />
          </label>

          <div v-if="!editing" class="field-card" :class="{ 'is-selected': isSelected('preferences.target_cities') }" role="button" tabindex="0" @click="selectPreference('target_cities')" @keydown.enter.prevent="selectPreference('target_cities')" @keydown.space.prevent="selectPreference('target_cities')">
            <div class="field-label-row"><span>意向城市</span><ResumeSourceBadge :status="preferenceStatus('target_cities')" /></div>
            <strong :class="{ 'is-placeholder': !preferences.target_cities.length }">{{ joined(preferences.target_cities) }}</strong>
          </div>
          <label v-else class="edit-field" :class="{ 'is-selected': isSelected('preferences.target_cities') }">
            <span class="field-label-row"><span>意向城市</span><ResumeSourceBadge :status="preferenceStatus('target_cities')" /></span>
            <input class="resume-input" type="text" :value="preferences.target_cities.join('、')" placeholder="多个城市用顿号或逗号分隔" :disabled="busy" @focus="selectPreference('target_cities')" @change="setPreferenceList('target_cities', $event)" />
          </label>

          <div v-if="!editing" class="field-card" :class="{ 'is-selected': isSelected('preferences.availability') }" role="button" tabindex="0" @click="selectPreference('availability')" @keydown.enter.prevent="selectPreference('availability')" @keydown.space.prevent="selectPreference('availability')">
            <div class="field-label-row"><span>到岗时间</span><ResumeSourceBadge :status="preferenceStatus('availability')" /></div>
            <strong :class="{ 'is-placeholder': !preferences.availability }">{{ preferences.availability || '未填写' }}</strong>
          </div>
          <label v-else class="edit-field" :class="{ 'is-selected': isSelected('preferences.availability') }">
            <span class="field-label-row"><span>到岗时间</span><ResumeSourceBadge :status="preferenceStatus('availability')" /></span>
            <input v-model="preferences.availability" class="resume-input" type="text" placeholder="例如：2027年7月；未知可留空" :disabled="busy" @focus="selectPreference('availability')" />
          </label>
        </div>
        <p class="hint-line"><Pencil :size="12" /> 点击任意字段可查看原文证据；修改过的字段不会再显示为“原文提取”。</p>
      </div>

      <!-- 教育经历 -->
      <div v-else-if="activeTab === 'education'" class="tab-panel" role="tabpanel">
        <div class="panel-heading">
          <div><h3>教育经历</h3><p>当前简历模型使用学校、专业与年级 / 学历信息字段，不额外虚构院校或时间条目。</p></div>
        </div>
        <div class="form-grid two-col">
          <template v-for="item in educationFields" :key="item.field">
            <div v-if="!editing" class="field-card" :class="{ 'is-selected': isSelected(`profile.${item.field}`) }" role="button" tabindex="0" @click="selectScalar(item.field)" @keydown.enter.prevent="selectScalar(item.field)" @keydown.space.prevent="selectScalar(item.field)">
              <div class="field-label-row"><span>{{ item.label }}</span><ResumeSourceBadge :status="scalarStatus(item.field)" /></div>
              <strong :class="{ 'is-placeholder': !profile[item.field].value }">{{ profile[item.field].value || '未填写' }}</strong>
            </div>
            <label v-else class="edit-field" :class="{ 'is-selected': isSelected(`profile.${item.field}`) }">
              <span class="field-label-row"><span>{{ item.label }}</span><ResumeSourceBadge :status="scalarStatus(item.field)" /></span>
              <input v-model="profile[item.field].value" class="resume-input" type="text" :placeholder="item.placeholder" :disabled="busy" @focus="selectScalar(item.field)" />
            </label>
          </template>
        </div>
      </div>

      <!-- 专业技能 -->
      <div v-else-if="activeTab === 'skills'" class="tab-panel" role="tabpanel">
        <div class="panel-heading">
          <div><h3>专业技能</h3><p>技能来自简历原文或你的补充；未提供证据的技能会明确标记为“用户补充”。</p></div>
          <Button v-if="editing" variant="outline" size="sm" :disabled="busy" @click="addSkill"><Plus :size="13" />添加技能</Button>
        </div>
        <div v-if="profile.skills.length" class="skill-list">
          <template v-for="(skill, index) in profile.skills" :key="index">
            <button
              v-if="!editing"
              type="button"
              class="skill-pill"
              :class="{ 'is-selected': isSelected(`profile.skills.${index}`) }"
              @click="selectSkill(index)"
            >
              <span>{{ skill.name || '未命名技能' }}</span>
              <ResumeSourceBadge :status="skillStatus(index)" compact />
            </button>
            <div v-else class="skill-edit-row" :class="{ 'is-selected': isSelected(`profile.skills.${index}`) }">
              <input v-model="skill.name" class="resume-input skill-input" type="text" placeholder="技能名称" :disabled="busy" @focus="selectSkill(index)" />
              <ResumeSourceBadge :status="skillStatus(index)" compact />
              <button type="button" class="icon-button danger" :disabled="busy" aria-label="删除该技能" @click="removeSkill(index)"><Trash2 :size="13" /></button>
            </div>
          </template>
        </div>
        <div v-else class="inline-empty">
          <span>还没有技能条目</span>
          <Button v-if="editing" variant="outline" size="sm" :disabled="busy" @click="addSkill"><Plus :size="13" />添加第一项技能</Button>
        </div>
      </div>

      <!-- 项目经历 -->
      <div v-else-if="activeTab === 'projects'" class="tab-panel" role="tabpanel">
        <div class="panel-heading">
          <div><h3>项目经历</h3><p>可增删项目条目；修改后的项目描述或技术栈会清除旧原文证据并标记为用户补充。</p></div>
          <Button v-if="editing" variant="outline" size="sm" :disabled="busy" @click="addProject"><Plus :size="13" />添加项目</Button>
        </div>
        <div v-if="profile.projects.length" class="project-list">
          <template v-for="(project, index) in profile.projects" :key="index">
            <button
              v-if="!editing"
              type="button"
              class="project-card"
              :class="{ 'is-selected': isSelected(`profile.projects.${index}`) }"
              @click="selectProject(index)"
            >
              <span class="project-card-head">
                <strong>{{ project.name || '未命名项目' }}</strong>
                <ResumeSourceBadge :status="projectStatus(index)" compact />
              </span>
              <span v-if="project.tech_stack.length" class="project-tech">{{ project.tech_stack.join(' · ') }}</span>
              <span class="project-desc">{{ project.description || '暂无项目描述' }}</span>
            </button>
            <div v-else class="project-edit-card">
              <div class="project-edit-head">
                <span class="project-edit-title">项目 {{ index + 1 }}</span>
                <ResumeSourceBadge :status="projectStatus(index)" compact />
                <button type="button" class="icon-button danger" :disabled="busy" aria-label="删除该项目" @click="removeProject(index)"><Trash2 :size="13" /></button>
              </div>
              <label class="edit-field"><span>项目名称</span><input v-model="project.name" class="resume-input" type="text" placeholder="项目名称必填" :disabled="busy" @focus="selectProject(index)" /></label>
              <label class="edit-field"><span>技术栈</span><input class="resume-input" type="text" :value="project.tech_stack.join('、')" placeholder="多个技术用顿号或逗号分隔" :disabled="busy" @focus="selectProject(index)" @change="setTechStack(project, $event)" /></label>
              <label class="edit-field"><span>项目描述</span><textarea v-model="project.description" class="resume-textarea" rows="3" placeholder="按实际经历填写，不要编造" :disabled="busy" @focus="selectProject(index)"></textarea></label>
            </div>
          </template>
        </div>
        <div v-else class="inline-empty">
          <span>还没有项目经历</span>
          <Button v-if="editing" variant="outline" size="sm" :disabled="busy" @click="addProject"><Plus :size="13" />添加第一段项目</Button>
        </div>
      </div>

      <!-- 其他经历 -->
      <div v-else class="tab-panel" role="tabpanel">
        <div class="panel-heading">
          <div><h3>其他经历与校验提示</h3><p>现有简历模型仅含工作年限以及提取时产生的冲突 / 校验提示，不虚构额外经历。</p></div>
        </div>
        <div class="form-grid two-col">
          <div v-if="!editing" class="field-card" :class="{ 'is-selected': isSelected('profile.work_experience_years') }" role="button" tabindex="0" @click="selectScalar('work_experience_years')" @keydown.enter.prevent="selectScalar('work_experience_years')" @keydown.space.prevent="selectScalar('work_experience_years')">
            <div class="field-label-row"><span>工作年限</span><ResumeSourceBadge :status="scalarStatus('work_experience_years')" /></div>
            <strong :class="{ 'is-placeholder': !profile.work_experience_years.value }">{{ profile.work_experience_years.value || '未填写' }}</strong>
          </div>
          <label v-else class="edit-field" :class="{ 'is-selected': isSelected('profile.work_experience_years') }">
            <span class="field-label-row"><span>工作年限</span><ResumeSourceBadge :status="scalarStatus('work_experience_years')" /></span>
            <input v-model="profile.work_experience_years.value" class="resume-input" type="text" placeholder="不限格式；未知可留空" :disabled="busy" @focus="selectScalar('work_experience_years')" />
          </label>
        </div>

        <div v-if="draft.profile.conflicts.length" class="info-block is-conflict">
          <h4>模型报告的矛盾信息 · 待你核对</h4>
          <div v-for="(conflict, cIndex) in draft.profile.conflicts" :key="`${conflict.field}-${cIndex}`" class="conflict-row">
            <p><strong>{{ SCALAR_FIELD_LABELS[conflict.field] ?? conflict.field }}</strong><span v-if="conflict.note">：{{ conflict.note }}</span></p>
            <div class="statement-list">
              <button
                v-for="(statement, sIndex) in conflict.statements"
                :key="sIndex"
                type="button"
                class="statement-button"
                :class="{ 'is-selected': isSelected(`profile.conflicts.${cIndex}.statements.${sIndex}`) }"
                @click="selectConflict(cIndex, sIndex)"
              >
                <span>{{ statement.value }}</span>
                <small>点击查看原文</small>
              </button>
            </div>
          </div>
        </div>

        <div v-if="draft.issues.length" class="info-block">
          <h4><Sparkles :size="13" />提取校验提示（{{ draft.issues.length }}）</h4>
          <ul class="issue-list">
            <li v-for="(issue, index) in draft.issues" :key="`${issue.path}-${index}`">
              <button type="button" class="issue-button" @click="selectIssue(index)">
                <span>{{ issue.message }}</span>
                <small v-if="issue.evidence">查看证据</small>
              </button>
            </li>
          </ul>
        </div>
        <div v-if="!draft.profile.conflicts.length && !draft.issues.length" class="inline-empty is-soft">
          <span>没有待核对的冲突或校验提示。</span>
        </div>
      </div>
    </div>
  </section>
</template>

<style scoped>
.resume-editor { overflow: hidden; }
.editor-head {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-start;
  justify-content: space-between;
  gap: 10px;
  padding: 16px 18px 12px;
}
.editor-eyebrow {
  display: flex;
  align-items: center;
  gap: 7px;
  color: #6a6e85;
  font-size: 10.5px;
  font-weight: 500;
  letter-spacing: 0.02em;
}
.draft-tag { padding: 2px 6px; border-radius: 5px; background: #f1f2f8; color: #81859c; font-size: 9.5px; font-weight: 600; }
.draft-tag.is-confirmed { background: #eaf8f0; color: #198554; }
.draft-tag.is-pending { background: #eef0ff; color: #5156c9; }
.draft-tag.is-inactive { background: #fff3da; color: #936014; }
.editor-head h2 { margin: 5px 0 0; color: #242438; font-size: 16px; font-weight: 600; letter-spacing: -0.015em; }
.editor-actions { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; }
.editor-tabs {
  display: flex;
  gap: 4px;
  overflow-x: auto;
  margin: 0 18px;
  padding: 4px;
  border: 1px solid #eceef6;
  border-radius: 10px;
  background: #f8f9fd;
}
.editor-tab {
  display: inline-flex;
  flex: 1 0 auto;
  align-items: center;
  justify-content: center;
  gap: 5px;
  min-height: 34px;
  border: 0;
  border-radius: 7px;
  background: transparent;
  color: #70748b;
  font-size: 11.5px;
  font-weight: 500;
  outline: none;
  padding: 0 9px;
  transition: background-color 150ms ease, color 150ms ease, box-shadow 150ms ease;
}
.editor-tab:hover { color: #3f4261; background: #ffffff; }
.editor-tab:focus-visible { box-shadow: 0 0 0 2px rgba(99, 102, 241, 0.3); }
.editor-tab.is-active { background: #ffffff; color: #565acc; box-shadow: 0 1px 3px rgba(39, 43, 88, 0.08); font-weight: 600; }
.tab-count { min-width: 16px; padding: 0 4px; border-radius: 999px; background: #e9ebff; color: #5e62cf; font-size: 9.5px; line-height: 16px; }
.tab-count.is-warn { background: #fff0d4; color: #98651a; }
.editor-body { padding: 16px 18px 18px; }
.tab-panel { display: grid; gap: 14px; }
.panel-heading { display: flex; flex-wrap: wrap; align-items: flex-start; justify-content: space-between; gap: 10px; }
.panel-heading h3 { margin: 0; color: #2b2c43; font-size: 13px; font-weight: 600; }
.panel-heading p { margin: 4px 0 0; color: #8589a0; font-size: 11px; line-height: 1.65; }
.form-grid { display: grid; gap: 11px 12px; }
.two-col { grid-template-columns: repeat(2, minmax(0, 1fr)); }
.field-card, .edit-field { min-width: 0; }
.field-card {
  display: flex;
  min-height: 74px;
  cursor: pointer;
  flex-direction: column;
  gap: 6px;
  align-items: flex-start;
  padding: 10px 12px;
  border: 1px solid #e7e9f2;
  border-radius: 9px;
  background: #ffffff;
  color: #242438;
  text-align: left;
  outline: none;
  transition: border-color 150ms ease, background-color 150ms ease, box-shadow 150ms ease;
}
.field-card:hover { border-color: #cbd0f5; background: #fdfdff; }
.field-card:focus-visible { box-shadow: 0 0 0 2px rgba(99, 102, 241, 0.28); }
.field-card.is-selected, .edit-field.is-selected .resume-input, .skill-edit-row.is-selected .resume-input { border-color: #aeb5f4; box-shadow: 0 0 0 3px rgba(99, 102, 241, 0.08); }
.field-card.is-selected { background: #fafaff; }
.field-label-row { display: flex; width: 100%; min-width: 0; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 6px; color: #6b6f86; font-size: 10.5px; line-height: 1.4; }
.field-card strong { color: #2b2c43; font-size: 12.5px; font-weight: 500; line-height: 1.55; overflow-wrap: anywhere; }
.field-card strong.is-placeholder { color: #9b9eb0; font-weight: 400; }
.edit-field { display: grid; gap: 5px; color: #6b6f86; font-size: 10.5px; }
.resume-input, .resume-textarea {
  width: 100%;
  box-sizing: border-box;
  border: 1px solid #dfe2ee;
  border-radius: 8px;
  outline: none;
  background: #ffffff;
  color: #2b2c43;
  font-family: inherit;
  font-size: 12px;
  line-height: 1.5;
  padding: 8px 10px;
  transition: border-color 150ms ease, box-shadow 150ms ease;
}
.resume-input { height: 36px; padding-top: 0; padding-bottom: 0; }
.resume-textarea { resize: vertical; min-height: 76px; }
.resume-input::placeholder, .resume-textarea::placeholder { color: #9a9db0; }
.resume-input:focus, .resume-textarea:focus { border-color: #aeb5f4; box-shadow: 0 0 0 3px rgba(99, 102, 241, 0.08); }
.resume-input:disabled, .resume-textarea:disabled { background: #f6f7fb; opacity: 0.7; }
.hint-line { display: flex; align-items: flex-start; gap: 5px; margin: 0; color: #8a8ea4; font-size: 10.5px; line-height: 1.6; }
.skill-list { display: flex; flex-wrap: wrap; gap: 8px; }
.skill-pill {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  border: 1px solid #e0e3fb;
  border-radius: 7px;
  background: #eef0ff;
  color: #5055c9;
  font-size: 12px;
  line-height: 1.4;
  padding: 5px 9px;
  outline: none;
  transition: border-color 150ms ease, box-shadow 150ms ease;
}
.skill-pill:hover, .skill-pill.is-selected { border-color: #aeb5f4; box-shadow: 0 0 0 2px rgba(99, 102, 241, 0.1); }
.skill-pill:focus-visible { box-shadow: 0 0 0 2px rgba(99, 102, 241, 0.3); }
.skill-edit-row { display: inline-flex; align-items: center; gap: 5px; padding: 3px; border: 1px solid transparent; border-radius: 9px; background: #f8f9fd; }
.skill-input { width: 126px; height: 32px; font-size: 11.5px; }
.icon-button { display: inline-flex; width: 30px; height: 30px; align-items: center; justify-content: center; border: 0; border-radius: 7px; background: transparent; color: #8a8ea4; outline: none; }
.icon-button:hover { background: #f0f1f7; color: #474b66; }
.icon-button.danger:hover { background: #fff0ef; color: #c24c4c; }
.icon-button:focus-visible { box-shadow: 0 0 0 2px rgba(99, 102, 241, 0.3); }
.project-list { display: grid; gap: 10px; }
.project-card {
  display: grid;
  gap: 5px;
  width: 100%;
  border: 1px solid #e7e9f2;
  border-radius: 10px;
  background: #ffffff;
  color: inherit;
  padding: 11px 12px;
  text-align: left;
  outline: none;
  transition: border-color 150ms ease, background-color 150ms ease, box-shadow 150ms ease;
}
.project-card:hover { border-color: #cbd0f5; background: #fdfdff; }
.project-card.is-selected { border-color: #aeb5f4; background: #fafaff; box-shadow: 0 0 0 3px rgba(99, 102, 241, 0.08); }
.project-card:focus-visible { box-shadow: 0 0 0 2px rgba(99, 102, 241, 0.3); }
.project-card-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 8px; }
.project-card-head strong { color: #303148; font-size: 12.5px; font-weight: 600; }
.project-tech { color: #565acc; font-size: 10.5px; line-height: 1.55; }
.project-desc { color: #676b82; font-size: 11.5px; line-height: 1.7; white-space: pre-wrap; }
.project-edit-card { display: grid; gap: 10px; padding: 11px 12px; border: 1px solid #e7e9f2; border-radius: 10px; background: #fafbfe; }
.project-edit-head { display: flex; align-items: center; gap: 7px; }
.project-edit-title { color: #4f526b; font-size: 11.5px; font-weight: 600; }
.project-edit-head .icon-button { margin-left: auto; }
.inline-empty { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; padding: 16px 12px; border: 1px dashed #dfe2ee; border-radius: 9px; color: #8a8ea4; font-size: 11.5px; }
.inline-empty.is-soft { background: #fafbfe; }
.info-block { display: grid; gap: 9px; padding: 12px 13px; border: 1px solid #e7e9f2; border-radius: 10px; background: #fafbfe; }
.info-block.is-conflict { border-color: #f0dfbd; background: #fffaf0; }
.info-block h4 { display: flex; align-items: center; gap: 5px; margin: 0; color: #3c3e56; font-size: 11.5px; font-weight: 600; }
.conflict-row p { margin: 0 0 6px; color: #775b30; font-size: 11px; line-height: 1.6; }
.statement-list { display: flex; flex-wrap: wrap; gap: 6px; }
.statement-button, .issue-button { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 6px; border: 1px solid #e5d7bc; border-radius: 7px; background: #fffefa; color: #5c4a2f; font-size: 10.5px; line-height: 1.5; padding: 5px 8px; text-align: left; outline: none; }
.statement-button:hover, .statement-button.is-selected { border-color: #c9ad77; }
.statement-button small, .issue-button small { color: #9a7c4c; font-size: 9.5px; }
.issue-list { display: grid; gap: 6px; margin: 0; padding: 0; list-style: none; }
.issue-button { width: 100%; border-color: #e1e4f0; background: #ffffff; color: #51556e; }
.issue-button:hover { border-color: #bcc3ef; }

@media (max-width: 520px) {
  .editor-head { padding: 14px 14px 10px; }
  .editor-tabs { margin: 0 12px; }
  .editor-body { padding: 14px; }
  .two-col { grid-template-columns: 1fr; }
  .editor-tab { font-size: 11px; padding: 0 7px; }
}
@media (min-width: 960px) {
  .resume-editor { display: flex; height: 100%; min-height: 0; flex-direction: column; }
  .editor-head, .editor-tabs { flex: 0 0 auto; }
  .editor-body { flex: 1 1 auto; min-height: 0; overflow-y: auto; overscroll-behavior: contain; }
}
</style>
