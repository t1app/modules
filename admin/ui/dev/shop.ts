// An example shop, described as the modules do: its news is left out, which has a widget the panel doesn't have yet.
import type { FileOfItem, Item, Pair, Photo, Row } from '../src/wire.ts'
import { action, choice, column, field, filter, type } from './describe.ts'
import { picture } from './pictures.ts'
import type { PretendModule, PretendType } from './server.ts'

const photo = (hue: number, shape: Parameters<typeof picture>[1], alt: string): Photo => ({
  media: `m/${shape}${hue}`,
  url: picture(hue, shape),
  alt,
  for: null,
})
const row = (options: string[], price: string, was: string | null, stock: number, sku: string): Row => ({
  id: sku.toLowerCase(),
  options,
  price,
  was,
  stock,
  sku,
})
const EURO = { currency: 'EUR' }

const SALE = [
  choice('live', 'On sale', 'good'),
  choice('draft', 'Draft', 'warn'),
  choice('archived', 'Archived'),
]
const products: PretendType = {
  type: type('products', 'product', 'Products', 'name', {
    ...EURO,
    can: { add: true, edit: true, delete: true, move: false },
    fields: [
      field('name', 'text', 'Name', { required: true, max_length: 120 }),
      field('text', 'long', 'Description'),
      field('photos', 'photos', 'Photos', {
        help: 'The first photo is shown in lists.',
        max_items: 20,
        for_rows: 'rows',
      }),
      field('choices', 'tags', 'What the buyer chooses', {
        help: 'Colour or size, for example. Leave it empty when there is only one version.',
        max_items: 3,
      }),
      field('rows', 'rows', 'Options and prices', {
        help: 'One row per version the buyer can choose.',
        one: 'option',
        columns_from: 'choices',
        min_items: 1,
        max_items: 100,
        fields: [
          field('price', 'money', 'Price', { required: true }),
          field('was', 'money', 'Was'),
          field('stock', 'number', 'In stock', { counted: true, min: 0, default: 0 }),
          field('sku', 'text', 'SKU', { max_length: 40 }),
        ],
      }),
      field('status', 'choice', 'Status', { choices: SALE, default: 'draft', aside: true }),
      field('cats', 'related', 'Categories', { to: 'categories', many: true, aside: true }),
      field('tags', 'tags', 'Tags', { aside: true, max_items: 20 }),
      field('address', 'text', 'Address', { aside: true, help: 'Under /products/ on the website.' }),
      field('seo', 'text', 'Title in search engines', {
        aside: true,
        help: 'Empty: the product’s name.',
      }),
    ],
    columns: [
      column('photo', 'photo', ''),
      column('name', 'text', 'Name'),
      column('status', 'choice', 'Status'),
      column('from_price', 'money', 'Price'),
      column('stock', 'number', 'In stock', { minor: true }),
      column('cats', 'related', 'Categories', { minor: true }),
      column('changed', 'date', 'Changed', { minor: true }),
    ],
    filters: [
      filter('status', 'Any status', { choices: SALE }),
      filter('cats', 'Any category', { to: 'categories' }),
      filter('low', 'Low stock', {}),
    ],
    actions: [
      action('sell', 'Put on sale', {
        when: { field: 'status', values: ['draft', 'archived'] },
        bulk: true,
      }),
      action('archive', 'Archive', { when: { field: 'status', values: ['live', 'draft'] }, bulk: true }),
    ],
  }),
  sets: { sell: { status: 'live' }, archive: { status: 'archived' } },
  list: (item) => {
    const rows = item.rows as Row[]
    const stock = rows.reduce((sum, each) => sum + Number(each.stock), 0)
    return {
      photo: (item.photos as Photo[])[0]?.url ?? null,
      from_price: rows.map((each) => String(each.price)).toSorted((a, b) => Number(a) - Number(b))[0],
      stock,
      low: stock < 5,
    }
  },
  items: [
    {
      id: 'morning-mug',
      name: 'Morning mug',
      text: 'A 300 ml mug, thrown by hand. Safe in the dishwasher.',
      status: 'live',
      cats: ['1'],
      tags: ['bestseller'],
      choices: ['Colour'],
      photos: [photo(25, 'mug', 'Brown mug on a table'), { ...photo(200, 'mug', 'The same mug in blue'), for: 'mug-bl' }],
      rows: [
        row(['Clay'], '24.00', null, 18, 'MUG-CL'),
        row(['Sea blue'], '26.00', null, 3, 'MUG-BL'),
        row(['Moss'], '26.00', null, 0, 'MUG-MO'),
      ],
      seo: 'Handmade 300 ml mug',
      address: 'morning-mug',
      changed: '2026-12-20',
    },
    {
      id: 'ramen-bowl',
      name: 'Ramen bowl',
      text: 'Deep and wide, 900 ml.',
      status: 'live',
      cats: ['2'],
      tags: [],
      choices: [],
      photos: [photo(150, 'bowl', 'Green bowl')],
      rows: [row([], '38.00', '45.00', 7, 'BWL-RM')],
      seo: '',
      address: 'ramen-bowl',
      changed: '2026-12-18',
    },
    {
      id: 'tall-vase',
      name: 'Tall vase',
      text: 'For long stems. 32 cm.',
      status: 'live',
      cats: ['4'],
      tags: ['gift'],
      choices: ['Finish'],
      photos: [photo(280, 'vase', 'Purple vase')],
      rows: [
        row(['Matte'], '64.00', null, 0, 'VAS-TM'),
        row(['Glazed'], '72.00', null, 2, 'VAS-TG'),
      ],
      seo: '',
      address: 'tall-vase',
      changed: '2026-12-15',
    },
    {
      id: 'dinner-plate',
      name: 'Dinner plate',
      text: '27 cm, sold one by one.',
      status: 'live',
      cats: ['3'],
      tags: [],
      choices: [],
      photos: [photo(40, 'plate', 'Sand plate')],
      rows: [row([], '29.00', null, 41, 'PLT-DN')],
      seo: '',
      address: 'dinner-plate',
      changed: '2026-12-11',
    },
    {
      id: 'espresso-cup',
      name: 'Espresso cup',
      text: '80 ml, in pairs.',
      status: 'draft',
      cats: ['1'],
      tags: ['gift'],
      choices: [],
      photos: [],
      rows: [row([], '32.00', null, 12, 'CUP-ES')],
      seo: '',
      address: 'espresso-cup',
      changed: '2026-12-21',
    },
    {
      id: 'winter-mug-2025',
      name: 'Winter mug 2025',
      text: 'Last year’s edition.',
      status: 'archived',
      cats: ['1'],
      tags: [],
      choices: [],
      photos: [photo(220, 'mug', 'Dark blue mug')],
      rows: [row([], '28.00', null, 0, 'MUG-W25')],
      seo: '',
      address: 'winter-mug-2025',
      changed: '2026-01-14',
    },
  ].map((item) => ({ ...EURO, ...item })),
}

const ORDER = [
  choice('awaiting', 'Awaiting payment', 'warn'),
  choice('paid', 'Paid', 'info'),
  choice('sent', 'Sent', 'good'),
  choice('refunded', 'Refunded'),
  choice('cancelled', 'Cancelled'),
]
const PAID = [
  choice('paid', 'Paid', 'good'),
  choice('refunded', 'Refunded'),
  choice('none', 'Not paid', 'warn'),
]
const read = { read_only: true }
const beside = { read_only: true, aside: true }
const line = (item: string, price: string, quantity: number, total: string): Row => ({
  id: item,
  item,
  price,
  quantity,
  total,
})
const order = (
  id: number,
  buyer: string,
  address: string,
  status: string,
  payment: string,
  total: string,
  placed: string,
  lines: Row[],
  note = '',
): Item => ({
  ...EURO,
  id: String(id),
  number: `#${id}`,
  buyer,
  email: `${buyer.split(' ')[0]!.toLowerCase()}@example.com`,
  address,
  status,
  payment,
  total,
  placed,
  lines,
  note,
})
const LENA = '12 Example Street\n1000 Sofia\nBulgaria'
const orders: PretendType = {
  type: type('orders', 'order', 'Orders', 'number', {
    ...EURO,
    fields: [
      field('lines', 'rows', 'Items', {
        ...read,
        one: 'item',
        fields: [
          field('item', 'text', 'Item', read),
          field('price', 'money', 'Price', read),
          field('quantity', 'number', 'Quantity', read),
          field('total', 'money', 'Total', read),
        ],
      }),
      field('note', 'long', 'Note from the buyer', read),
      field('status', 'choice', 'Status', { ...beside, choices: ORDER }),
      field('payment', 'choice', 'Payment', { ...beside, choices: PAID }),
      field('total', 'money', 'Total', beside),
      field('placed', 'date', 'Placed', beside),
      field('buyer', 'text', 'Buyer', beside),
      field('email', 'text', 'Email', { ...beside, copy: true }),
      field('address', 'long', 'Address', { ...beside, copy: true }),
    ],
    columns: [
      column('number', 'text', 'Order'),
      column('buyer', 'text', 'Buyer'),
      column('status', 'choice', 'Status'),
      column('payment', 'choice', 'Payment', { minor: true }),
      column('total', 'money', 'Total'),
      column('placed', 'date', 'Placed', { minor: true }),
    ],
    filters: [filter('status', 'Any status', { choices: ORDER })],
    actions: [
      action('send', 'Mark as sent', {
        main: true,
        bulk: true,
        when: { field: 'status', values: ['paid'] },
        confirm: 'Mark as sent?',
      }),
      action('cancel', 'Cancel order', {
        destructive: true,
        when: { field: 'status', values: ['awaiting'] },
        confirm: 'Cancel this order? Its items go back on sale.',
      }),
    ],
  }),
  sets: { send: { status: 'sent' }, cancel: { status: 'cancelled' } },
  waits: ({ status }) => status === 'paid',
  items: [
    order(1042, 'Lena Example', LENA, 'paid', 'paid', '74.00', '2026-12-21', [
      line('Morning mug, Clay', '24.00', 2, '48.00'),
      line('Morning mug, Sea blue', '26.00', 1, '26.00'),
    ], 'It’s a present, please leave the receipt out.'),
    order(1041, 'Tom Sample', '4 Sample Lane\n10115 Berlin\nGermany', 'paid', 'paid', '72.00', '2026-12-20', [
      line('Tall vase, Glazed', '72.00', 1, '72.00'),
    ]),
    order(1040, 'Ines Demo', '9 Demo Road\n1100 Lisbon\nPortugal', 'awaiting', 'none', '58.00', '2026-12-20', [
      line('Dinner plate', '29.00', 2, '58.00'),
    ]),
    order(1039, 'Paul Test', '7 Test Avenue\n75002 Paris\nFrance', 'sent', 'paid', '38.00', '2026-12-17', [
      line('Ramen bowl', '38.00', 1, '38.00'),
    ]),
    order(1038, 'Lena Example', LENA, 'refunded', 'refunded', '29.00', '2026-12-12', [
      line('Dinner plate', '29.00', 1, '29.00'),
    ]),
  ],
}

const inCategory = (id: string) =>
  products.items.filter((product) => (product.cats as string[]).includes(id)).length
const categories: PretendType = {
  type: type('categories', 'category', 'Categories', 'name', {
    can: { add: true, edit: true, delete: true, move: true },
    fields: [
      field('name', 'text', 'Name', { required: true }),
      field('parent', 'related', 'Under', {
        to: 'categories',
        fixed: true,
        help: 'Leave it empty for a main category.',
      }),
    ],
    columns: [
      column('name', 'text', 'Name'),
      column('parent', 'related', 'Under'),
      column('products', 'number', 'Products'),
    ],
  }),
  list: ({ id }) => ({ products: inCategory(id) }),
  items: ['Mugs and cups', 'Bowls', 'Plates', 'Vases', 'Gift sets'].map((name, index) => ({
    id: String(index + 1),
    name,
    parent: index === 4 ? '1' : null,
  })),
}

const page = (id: string, name: string, address: string, shown: boolean, changed: string): Item => ({
  id,
  name,
  address,
  shown,
  changed,
})
const pages: PretendType = {
  type: type('pages', 'page', 'Pages', 'name', {
    note: 'A change makes a new version of the website, visible after publishing.',
    can: { add: false, edit: true, delete: false, move: true },
    fields: [
      field('name', 'text', 'Name', { required: true, help: 'Also its name in the website’s menu.' }),
      field('shown', 'bool', 'Show this page on the website'),
      field('address', 'text', 'Address', read),
    ],
    columns: [
      column('name', 'text', 'Name'),
      column('address', 'text', 'Address'),
      column('shown', 'bool', 'On the website'),
      column('changed', 'date', 'Changed', { minor: true }),
    ],
  }),
  items: [
    page('_', 'Home', '/', true, '2026-12-19'),
    page('shop', 'Shop', '/shop', true, '2026-12-19'),
    page('about', 'About the studio', '/about', true, '2026-12-10'),
    page('contact', 'Contact', '/contact', true, '2026-12-08'),
    page('workshops', 'Workshops', '/workshops', false, '2026-12-21'),
  ],
}

const READ = [choice('new', 'New', 'info'), choice('read', 'Read')]
const answer = (id: string, who: string, form: string, answers: Record<string, string>, date: string, state: string, files: FileOfItem[] = []): Item => ({
  id,
  who,
  email: answers.Email ?? '',
  phone: answers.Phone ?? '',
  answers: Object.entries(answers).map(([label, text]) => ({ label, text })),
  files,
  form,
  page: '/contact/',
  date,
  state,
})
const answers: PretendType = {
  type: type('answers', 'answer', 'Answers', 'who', {
    can: { add: false, edit: false, delete: true, move: false },
    fields: [
      field('who', 'text', 'From', read),
      field('answers', 'pairs', 'What they wrote', read),
      field('files', 'files', 'Files', { ...read, help: 'From a visitor, and not checked for viruses. Open only what you expected.' }),
      field('email', 'text', 'Email', { ...beside, copy: true, mailto: true }),
      field('phone', 'text', 'Phone', { ...beside, copy: true }),
      field('form', 'text', 'Form', beside),
      field('date', 'datetime', 'Received', beside),
      field('page', 'text', 'Sent from', beside),
      field('state', 'choice', 'State', { ...beside, choices: READ }),
      field('first', 'text', 'First answer', beside),
    ],
    columns: [
      column('who', 'text', 'From', { under: 'first' }),
      column('form', 'text', 'Form', { minor: true }),
      column('state', 'choice', ''),
      column('date', 'datetime', 'Received'),
    ],
    filters: [
      filter('form', 'All forms', { choices: ['Ask for a price', 'Work with us'].map((name) => choice(name, name)) }),
      filter('state', 'New and read', { choices: READ }),
    ],
    actions: [
      action('seen', 'Mark as read', { when: { field: 'state', values: ['new'] }, bulk: true }),
      action('unread', 'Mark as new', { when: { field: 'state', values: ['read'] }, bulk: true }),
    ],
    on_open: 'seen',
  }),
  sets: { seen: { state: 'read' }, unread: { state: 'new' } },
  waits: ({ state }) => state === 'new',
  list: ({ who, email, phone, answers }) => ({
    first: (answers as Pair[]).map(({ text }) => text).find((text) => ![who, email, phone].includes(text)),
  }),
  items: [
    answer(
      '1',
      'Noah Example',
      'Ask for a price',
      {
        'Your name': 'Noah Example',
        Email: 'noah@example.com',
        Phone: '+44 20 7946 0000',
        'What should we make?': 'Six ramen bowls for a restaurant, larger than the ones in the shop.\n\nThey should stack.',
        'When do you need them?': '2027-02-01',
        'I have read how my data is used': 'Yes',
      },
      '2026-12-22T09:12:00+00:00',
      'new',
    ),
    answer(
      '2',
      'Eva Sample',
      'Work with us',
      {
        'Your name': 'Eva Sample',
        Email: 'eva@example.com',
        'Where did you work before?': '1. Studio: Clay and Fire, Years: 3\n2. Studio: The Red Kiln, Years: 1',
        'Your CV': 'eva-sample-cv.pdf, my-best-bowl.jpg',
      },
      '2026-12-21T17:40:00+00:00',
      'new',
      [
        { id: '1', name: 'eva-sample-cv.pdf', size: 248_000 },
        { id: '2', name: 'my-best-bowl.jpg', size: 3_400_000 },
      ],
    ),
    answer('3', 'Tom Sample', 'Ask for a price', { 'Your name': 'Tom Sample', 'What should we make?': 'A vase like the blue one, but taller.' }, '2026-12-16T08:05:00+00:00', 'read'),
  ],
}

const payment = (id: string, what: string, amount: string, state: string, date: string): Item => ({
  ...EURO,
  id,
  what,
  amount,
  state,
  date,
  stripe: 'https://dashboard.stripe.com/test/payments/example',
})
const payments: PretendType = {
  type: type('payments', 'payment', 'Payments', 'what', {
    fields: [
      field('what', 'text', 'For', read),
      field('amount', 'money', 'Amount', read),
      field('state', 'choice', 'Status', { ...read, choices: PAID }),
      field('date', 'date', 'Date', read),
      field('stripe', 'link', 'In Stripe', read),
    ],
    columns: [
      column('what', 'text', 'For'),
      column('state', 'choice', 'Status'),
      column('amount', 'money', 'Amount'),
      column('date', 'date', 'Date'),
    ],
    filters: [filter('state', 'Any status', { choices: PAID })],
  }),
  items: [
    payment('1', 'Order #1042', '74.00', 'paid', '2026-12-21'),
    payment('2', 'Order #1041', '72.00', 'paid', '2026-12-20'),
    payment('3', 'Order #1039', '38.00', 'paid', '2026-12-17'),
    payment('4', 'Order #1038', '29.00', 'refunded', '2026-12-12'),
  ],
}

const visitors: PretendType = {
  type: type('visitors', 'visitor', 'Visitors', 'name', {
    can: { add: false, edit: false, delete: true, move: false },
    fields: [
      field('name', 'text', 'Name', read),
      field('email', 'text', 'Email', { ...read, copy: true }),
      field('created', 'date', 'First sign-in', read),
      field('last', 'date', 'Last sign-in', read),
    ],
    columns: [
      column('name', 'text', 'Name'),
      column('email', 'text', 'Email'),
      column('last', 'date', 'Last sign-in', { minor: true }),
    ],
  }),
  items: [
    { id: '1', name: 'Lena Example', email: 'lena@example.com', created: '2026-11-03', last: '2026-12-21' },
    { id: '2', name: 'Paul Test', email: 'paul@example.com', created: '2026-12-17', last: '2026-12-17' },
  ],
}

const module = (key: string, title: string, description: string, types: PretendType[]): PretendModule => ({
  key,
  title,
  description,
  export: true,
  types,
})

export const shop: PretendModule[] = [
  module('shop', 'Shop', 'Products, orders and categories.', [products, orders, categories]),
  module('cms', 'Pages', 'The website’s pages. Their texts and design are edited in the app.', [pages]),
  module('forms', 'Forms', 'What visitors sent with the website’s forms.', [answers]),
  module('payments', 'Payments', 'Payments taken on the website.', [payments]),
  module('visitors', 'Visitors', 'People who signed in on the website.', [visitors]),
]
