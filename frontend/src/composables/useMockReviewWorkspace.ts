/** 求职复盘 Mock 模式：仅使用内存合成数据，不请求任何真实业务接口或模型。 */
import { reactive, ref } from 'vue'
import { createMockReviewStore } from '@/mocks/review'
import type {
  FeedbackCreatePayload,
  ReviewController,
  ReviewOverview,
  ReviewPreparation,
  ReviewRange,
  ReviewRunResponse,
} from '@/types/review'

function wait(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms))
}

function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : '合成演示数据处理失败。'
}

export function useMockReviewWorkspace(): ReviewController {
  const store = createMockReviewStore()
  const overview = ref<ReviewOverview | null>(null)
  const overviewLoading = ref(false)
  const overviewError = ref('')
  const preparation = ref<ReviewPreparation | null>(null)
  const preparationLoading = ref(false)
  const preparationError = ref('')
  const generating = ref(false)
  const submittingFeedback = ref(false)
  const error = ref('')
  const errorCode = ref('')
  const notice = ref('')
  const reviewResult = ref<ReviewRunResponse | null>(null)
  let overviewSeq = 0
  let preparationSeq = 0
  let runSeq = 0

  async function loadOverview(range: ReviewRange): Promise<boolean> {
    const seq = ++overviewSeq
    overviewLoading.value = true
    overviewError.value = ''
    overview.value = null
    await wait(120)
    if (seq !== overviewSeq) return false
    try {
      overview.value = store.overview(range)
      return true
    } catch (err: unknown) {
      overview.value = null
      overviewError.value = `读取合成演示数据失败：${errorMessage(err)}`
      return false
    } finally {
      if (seq === overviewSeq) overviewLoading.value = false
    }
  }

  async function prepareReview(applicationIds: string[]): Promise<ReviewPreparation | null> {
    if (!applicationIds.length) {
      preparationSeq += 1
      preparation.value = null
      preparationLoading.value = false
      preparationError.value = ''
      return null
    }
    const seq = ++preparationSeq
    preparationLoading.value = true
    preparationError.value = ''
    preparation.value = null
    await wait(80)
    if (seq !== preparationSeq) return null
    try {
      const result = store.preparation([...applicationIds])
      preparation.value = result
      return result
    } catch (err: unknown) {
      preparation.value = null
      preparationError.value = `核对合成数据范围失败：${errorMessage(err)}`
      return null
    } finally {
      if (seq === preparationSeq) preparationLoading.value = false
    }
  }

  async function generateReview(
    applicationIds: string[],
    consentDigest: string,
  ): Promise<ReviewRunResponse | null> {
    if (generating.value) return null
    const seq = ++runSeq
    generating.value = true
    error.value = ''
    errorCode.value = ''
    notice.value = ''
    reviewResult.value = null
    await wait(520)
    if (seq !== runSeq) return null
    try {
      const result = store.run([...applicationIds], consentDigest)
      if (seq !== runSeq) return null
      reviewResult.value = result
      return result
    } catch (err: unknown) {
      if (seq !== runSeq) return null
      reviewResult.value = null
      error.value = `生成复盘失败：${errorMessage(err)}`
      errorCode.value =
        err && typeof err === 'object' && 'code' in err ? String((err as { code?: unknown }).code ?? '') : ''
      return null
    } finally {
      if (seq === runSeq) generating.value = false
    }
  }

  async function recordFeedback(payload: FeedbackCreatePayload): Promise<boolean> {
    if (submittingFeedback.value) return false
    submittingFeedback.value = true
    error.value = ''
    errorCode.value = ''
    notice.value = ''
    await wait(120)
    try {
      store.addFeedback(payload)
      notice.value = '合成反馈已保存到当前页面内存（不会持久化，也不改变投递状态）。'
      return true
    } catch (err: unknown) {
      error.value = `保存合成反馈失败：${errorMessage(err)}`
      return false
    } finally {
      submittingFeedback.value = false
    }
  }

  function clearReviewResult(): void {
    runSeq += 1
    generating.value = false
    reviewResult.value = null
  }

  function clearPreparation(): void {
    preparationSeq += 1
    preparation.value = null
    preparationLoading.value = false
    preparationError.value = ''
  }

  function clearFeedback(): void {
    error.value = ''
    errorCode.value = ''
    notice.value = ''
  }

  return reactive({
    isMock: true,
    overview,
    overviewLoading,
    overviewError,
    preparation,
    preparationLoading,
    preparationError,
    generating,
    submittingFeedback,
    error,
    errorCode,
    notice,
    reviewResult,
    loadOverview,
    prepareReview,
    generateReview,
    recordFeedback,
    clearReviewResult,
    clearPreparation,
    clearFeedback,
  }) as ReviewController
}
