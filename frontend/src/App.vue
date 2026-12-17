<script setup>
import AppFooter from './components/AppFooter.vue';
import TopBar from './components/TopBar.vue';
</script>

<template>
  <TopBar></TopBar>
  <RouterView />
  <AppFooter />
</template>
