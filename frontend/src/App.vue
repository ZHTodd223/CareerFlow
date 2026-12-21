<script setup lang="ts">
import { RouterView } from 'vue-router'
import { TooltipProvider } from '@/components/ui/tooltip'
</script>

<template>
  <TooltipProvider :delay-duration="180" :skip-delay-duration="260">
    <RouterView />
  </TooltipProvider>
</template>
