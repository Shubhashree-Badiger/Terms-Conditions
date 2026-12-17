/* global chrome */
/*
 * Background service worker for the T&C Analyzer extension.
 *
 * Messaging between the popup and the content script is done directly via
 * chrome.tabs.sendMessage, so this worker is intentionally light. It just logs
 * install and keeps the extension's event page registered.
 */
chrome.runtime.onInstalled.addListener(() => {
  console.log("T&C Analyzer installed. Backend expected at http://localhost:8090");
});
