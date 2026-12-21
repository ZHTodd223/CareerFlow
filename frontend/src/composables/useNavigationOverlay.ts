import { ref } from 'vue'

const isSearchOpen = ref(false)
const isMobileNavOpen = ref(false)

export function useNavigationOverlay() {
  function openNavigationSearch() {
    isSearchOpen.value = true
  }

  function setNavigationSearchOpen(value: boolean) {
    isSearchOpen.value = value
  }

  function openMobileNavigation() {
    isMobileNavOpen.value = true
  }

  function setMobileNavigationOpen(value: boolean) {
    isMobileNavOpen.value = value
  }

  function closeMobileNavigation() {
    isMobileNavOpen.value = false
  }

  return {
    isSearchOpen,
    isMobileNavOpen,
    openNavigationSearch,
    setNavigationSearchOpen,
    openMobileNavigation,
    setMobileNavigationOpen,
    closeMobileNavigation,
  }
}
