chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  if (msg.action === "elementPicked") {
    chrome.runtime.sendMessage({
      action: "elementPicked",
      selector: msg.selector,
      type: msg.type,
      url: msg.url
    });
  }
});
