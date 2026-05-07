const { defineConfig } = require('@playwright/test');

module.exports = defineConfig({
  testDir: '.',
  testMatch: ['demo.spec.js'],
  timeout: 30000,
  use: {
    headless: true
  }
});
