const chatForm = document.querySelector('#chat-form');
const chatInput = document.querySelector('#chat-input');
const chatSend = document.querySelector('#chat-send');
const chatMessages = document.querySelector('#chat-messages');
const chatStatus = document.querySelector('#chat-status');
const chatPanel = document.querySelector('#policy-chat');
const chatToggle = document.querySelector('#chat-toggle');
const chatClose = document.querySelector('#chat-close');
const chatHistory = [];

function setChatOpen(isOpen) {
  chatPanel.hidden = !isOpen;
  chatToggle.setAttribute('aria-expanded', String(isOpen));
  if (isOpen) chatInput.focus();
  else chatToggle.focus();
}

chatToggle.addEventListener('click', () => setChatOpen(chatPanel.hidden));
chatClose.addEventListener('click', () => setChatOpen(false));
document.addEventListener('keydown', event => {
  if (event.key === 'Escape' && !chatPanel.hidden) setChatOpen(false);
});

const localKnowledge = {
  product: {
    answer: 'Я отвечаю по учебным условиям демополиса версии demo-v1. Это прототип, а не консультация страховщика.',
    source: 'Учебная база условий · demo-v1'
  },
  coverage: {
    answer: 'В прототипе рассматривается задержка авиарейса. Точный порог задержки и полный перечень покрываемых событий пока не согласованы, поэтому подтвердить покрытие конкретного случая я не могу.',
    source: 'Учебная база условий · demo-v1'
  },
  payout: {
    answer: 'Выплата зависит от условий полиса и подтверждённых расходов. Лимит и формула пока не предоставлены. В демо сумму нельзя достоверно назвать.',
    source: 'Учебная база условий · demo-v1'
  },
  price: {
    answer: 'Цена учебного полиса пока не задана.',
    source: 'Учебная база условий · demo-v1'
  },
  documents: {
    answer: 'Список документов для обращения пока не согласован. Я не буду придумывать требования.',
    source: 'Учебная база условий · demo-v1'
  },
  exclusions: {
    answer: 'Перечень исключений пока не предоставлен. Чтобы ответить точно, нужны утверждённые условия полиса.',
    source: 'Учебная база условий · demo-v1'
  },
  weather: {
    answer: 'Учебный прогноз показывает возможный риск задержки, но сам по себе не подтверждает страховой случай и не гарантирует выплату.',
    source: 'Учебная база условий · demo-v1'
  },
  no_weather: {
    answer: 'Если данных о погоде нет, оценить риск нельзя. Это не означает низкий риск. Попробуйте проверить прогноз позже; условия полиса можно посмотреть отдельно.',
    source: 'Учебная база условий · demo-v1'
  },
  claim: {
    answer: 'После оформления учебного полиса откройте раздел «Мои обращения» и опишите событие. Проверка события и расчёт выплаты пока подключаются отдельно.',
    source: 'Учебная база условий · demo-v1'
  }
};

const topicKeywords = [
  ['no_weather', ['нет данных', 'отсутствуют данные', 'прогноз недоступ', 'не загрузил']],
  ['exclusions', ['исключен', 'не покрыва', 'не выплат', 'отказ']],
  ['coverage', ['покрыва', 'страхует', 'застрахован', 'что входит']],
  ['payout', ['выплат', 'компенсац', 'сумм', 'сколько получ', 'лимит']],
  ['price', ['цен', 'стоим', 'сколько стоит', 'преми']],
  ['documents', ['документ', 'справк', 'чек', 'подтвердить']],
  ['weather', ['прогноз', 'погод', 'ветер', 'задержк', 'риск']],
  ['claim', ['обращен', 'заявлен', 'подать', 'произошло событие']],
  ['product', ['помощник', 'что это', 'демополис', 'условия']]
];

function detectLocalTopic(question, history) {
  const normalized = question.toLowerCase().replaceAll('ё', 'е');
  for (const [topic, words] of topicKeywords) {
    if (words.some(word => normalized.includes(word))) return topic;
  }
  for (const message of [...history].reverse()) {
    if (message.role === 'assistant' && localKnowledge[message.topic]) return message.topic;
  }
  return 'product';
}

function appendMessage(role, content, source = '', topic = '') {
  const article = document.createElement('article');
  article.className = `chat-message ${role === 'assistant' ? 'assistant-message' : 'user-message'}`;
  const text = document.createElement('p');
  text.textContent = content;
  article.append(text);
  if (source) {
    const citation = document.createElement('small');
    citation.textContent = source;
    article.append(citation);
  }
  chatMessages.append(article);
  chatMessages.scrollTop = chatMessages.scrollHeight;
  if (role === 'assistant') chatHistory.push({ role, content, topic });
  else chatHistory.push({ role, content });
}

async function getAnswer(question) {
  const history = chatHistory.slice(-12);
  if (location.protocol === 'file:') {
    const topic = detectLocalTopic(question, history);
    return { ...localKnowledge[topic], topic };
  }

  try {
    const response = await fetch('/api/assistant', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ question, history })
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.detail || 'Не удалось получить ответ.');
    return result;
  } catch (error) {
    if (error instanceof SyntaxError || error instanceof TypeError) {
      const topic = detectLocalTopic(question, history);
      return { ...localKnowledge[topic], topic };
    }
    throw error;
  }
}

chatForm.addEventListener('submit', async event => {
  event.preventDefault();
  const question = chatInput.value.trim();
  if (!question) return;

  appendMessage('user', question);
  chatInput.value = '';
  chatInput.disabled = true;
  chatSend.disabled = true;
  chatStatus.textContent = 'Ищу ответ в учебной базе…';

  try {
    const result = await getAnswer(question);
    appendMessage('assistant', result.answer, result.source, result.topic);
    chatStatus.textContent = '';
  } catch (error) {
    chatStatus.textContent = error.message || 'Не удалось получить ответ. Попробуйте ещё раз.';
  } finally {
    chatInput.disabled = false;
    chatSend.disabled = false;
    chatInput.focus();
  }
});

for (const button of document.querySelectorAll('.chat-suggestions button')) {
  button.addEventListener('click', () => {
    chatInput.value = button.dataset.question;
    chatForm.requestSubmit();
  });
}
