/** 求职复盘真实模式控制器：接口失败只展示真实错误，不回退 Mock；授权摘要原样回传。 */
import { reactive, ref } from 'vue'
import { reviewApi, ReviewApiError } from '@/services/reviewApi'
import type {
  FeedbackCreatePayload,
  ReviewController,
  ReviewOverview,
  ReviewPreparation,
  ReviewRange,
  ReviewRunResponse,
} from '@/types/review'

function messageOf(error: unknown): string {
  if (error instanceof ReviewApiError) return error.message
  if (error instanceof Error) return error.message
  return '请求失败，请检查本地后端服务状态。'
}

export function useRealReviewWorkspace(): ReviewController {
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
    try {
      const result = await reviewApi.getOverview(range)
      if (seq !== overviewSeq) return false
      overview.value = result
      return true
    } catch (err: unknown) {
      if (seq !== overviewSeq) return false
      overview.value = null
      overviewError.value = `读取求职复盘数据失败：${messageOf(err)}`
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
    try {
      const result = await reviewApi.prepare([...applicationIds])
      if (seq !== preparationSeq) return null
      preparation.value = result
      return result
    } catch (err: unknown) {
      if (seq !== preparationSeq) return null
      preparation.value = null
      preparationError.value = `核对所选数据范围失败：${messageOf(err)}`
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
    try {
      const result = await reviewApi.run({
        application_ids: [...applicationIds],
        consented: true,
        consent_digest: consentDigest,
      })
      if (seq !== runSeq) return null
      reviewResult.value = result
      return result
    } catch (err: unknown) {
      if (seq !== runSeq) return null
      reviewResult.value = null
      error.value = `生成复盘失败：${messageOf(err)}`
      errorCode.value = err instanceof ReviewApiError ? err.code : ''
      return null
    } finally {
      // 只有本次模型请求真正结束后才释放运行中保护；clearReviewResult 只丢弃结果，
      // 不能把仍在调用的旧请求当成已停止。
      generating.value = false
    }
  }

  async function recordFeedback(payload: FeedbackCreatePayload): Promise<boolean> {
    if (submittingFeedback.value) return false
    submittingFeedback.value = true
    error.value = ''
    errorCode.value = ''
    notice.value = ''
    try {
      await reviewApi.createFeedback(payload.application_id, payload)
      notice.value = '反馈已保存；投递状态与状态历史未被修改。'
      return true
    } catch (err: unknown) {
      error.value = `保存反馈失败：${messageOf(err)}`
      errorCode.value = err instanceof ReviewApiError ? err.code : ''
      return false
    } finally {
      submittingFeedback.value = false
    }
  }

  function clearReviewResult(): void {
    // 只作废旧结果并让旧响应被忽略；generating 由 generateReview 的 finally
    // 在请求真正结束后释放，避免旧请求仍在运行时再次触发模型调用。
    runSeq += 1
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
    isMock: false,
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
