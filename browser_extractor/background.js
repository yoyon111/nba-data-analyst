importScripts('config.js')

const APP_BASE = 'http://127.0.0.1:8010'
const TOKEN = self.BROWSER_EXTRACTOR_TOKEN
const MAX_ACTIVE_TABS = 2
let activeTabs = 0
let polling = false

async function sendResult(job, result) {
  await fetch(`${APP_BASE}/browser-extractor/result`, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      'X-Browser-Extractor-Token': TOKEN,
    },
    body: JSON.stringify({
      id: job.id,
      url: job.url,
      text: result.text || '',
      published_date: result.published_date || '',
      page_title: result.page_title || '',
      page_url: result.page_url || '',
      error: result.error || '',
    }),
  })
}

function readVisibleArticle() {
  const headline = document.querySelector('h1')
  const pageTitle = (headline?.innerText || document.title || '').trim()
  const pageUrl = location.href
  const publicationDate =
    document.querySelector('meta[property="article:published_time"]')?.content ||
    document.querySelector('meta[itemprop="datePublished"]')?.content ||
    document.querySelector('meta[name="datePublished"]')?.content ||
    document.querySelector('article time[datetime]')?.dateTime || ''

  // NBA pages keep the requested story in pageObject while the visible page
  // can also contain complete related stories. Match its slug to this URL.
  try {
    const nextData = document.querySelector('script#__NEXT_DATA__')?.textContent
    const page = nextData && JSON.parse(nextData)?.props?.pageProps?.pageObject
    const requestedSlug = location.pathname.replace(/\/$/, '').split('/').pop()?.toLowerCase()
    if (page?.type === 'article' && page.slug?.toLowerCase() === requestedSlug && Array.isArray(page.contentStructured)) {
      const paragraphs = page.contentStructured.map((block) => {
        if (typeof block?.text === 'string' && block.text.trim()) return block.text.trim()
        if (typeof block?.html !== 'string') return ''
        const container = document.createElement('div')
        container.innerHTML = block.html
        return (container.textContent || '').trim()
      }).filter(Boolean)
      const text = paragraphs.join('\n\n')
      if (text.length >= 500 && paragraphs.length >= 4) {
        return {
          text: text.slice(0, 100000),
          published_date: page.date || publicationDate,
          page_title: page.title || pageTitle,
          page_url: pageUrl,
        }
      }
    }
  } catch (_) {
    // Continue with the visible article when page-owned data is unavailable.
  }

  function bestText(candidates) {
    let best = { text: '', paragraphCount: 0 }
    for (const candidate of candidates) {
      const paragraphs = [...candidate.querySelectorAll('p, h2, h3')]
        .map((node) => (node.innerText || '').trim())
        .filter((line) => line.length >= 20)
      const text = paragraphs.join('\n\n')
      if (text.length > best.text.length) best = { text, paragraphCount: paragraphs.length }
    }
    return best
  }
  const articles = [...document.querySelectorAll('section[name="articleBody"], article')]
  const headlineArticles = headline ? articles.filter((candidate) => candidate.contains(headline)) : []
  if (articles.length > 1 && headlineArticles.length === 0) {
    return { error: 'Multiple article bodies were visible, but none contained the page headline.', page_title: pageTitle, page_url: pageUrl }
  }
  let best = bestText(headlineArticles.length ? headlineArticles : articles)
  if (best.text.length < 500 && articles.length <= 1) best = bestText(document.querySelectorAll('main'))
  if (best.text.length < 500 || best.paragraphCount < 4) {
    return { error: 'No complete article text was visible in Chrome.', page_title: pageTitle, page_url: pageUrl }
  }
  return { text: best.text.slice(0, 100000), published_date: publicationDate, page_title: pageTitle, page_url: pageUrl }
}

function waitForTab(tabId, timeoutMs = 22000) {
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => {
      chrome.tabs.onUpdated.removeListener(onUpdated)
      reject(new Error('Chrome article page load timed out.'))
    }, timeoutMs)
    function onUpdated(updatedId, info) {
      if (updatedId !== tabId || info.status !== 'complete') return
      clearTimeout(timer)
      chrome.tabs.onUpdated.removeListener(onUpdated)
      resolve()
    }
    chrome.tabs.onUpdated.addListener(onUpdated)
    chrome.tabs.get(tabId).then((tab) => {
      if (tab.status === 'complete') onUpdated(tabId, { status: 'complete' })
    }).catch(() => {})
  })
}

async function processJob(job) {
  activeTabs += 1
  let tabId = null
  try {
    const tab = await chrome.tabs.create({ url: job.url, active: false })
    tabId = tab.id
    await waitForTab(tabId)
    await new Promise((resolve) => setTimeout(resolve, 1200))
    const execution = await chrome.scripting.executeScript({
      target: { tabId },
      func: readVisibleArticle,
    })
    await sendResult(job, execution?.[0]?.result || { error: 'Chrome returned no page text.' })
  } catch (error) {
    await sendResult(job, { error: String(error?.message || error).slice(0, 450) }).catch(() => {})
  } finally {
    if (tabId !== null) await chrome.tabs.remove(tabId).catch(() => {})
    activeTabs -= 1
    pollForWork()
  }
}

async function pollForWork() {
  if (polling || activeTabs >= MAX_ACTIVE_TABS) return
  polling = true
  try {
    const response = await fetch(`${APP_BASE}/browser-extractor/job`, {
      headers: { 'X-Browser-Extractor-Token': TOKEN },
    })
    if (!response.ok) return
    const data = await response.json()
    if (data.job) processJob(data.job)
  } catch (_) {
    // The app may be closed; the next alarm or poll will reconnect.
  } finally {
    polling = false
  }
}

function startPolling() {
  chrome.alarms.create('article-fallback-poll', { periodInMinutes: 0.5 })
  pollForWork()
}

chrome.runtime.onInstalled.addListener(startPolling)
chrome.runtime.onStartup.addListener(startPolling)
chrome.alarms.onAlarm.addListener((alarm) => {
  if (alarm.name === 'article-fallback-poll') pollForWork()
})
setInterval(pollForWork, 3000)
startPolling()
