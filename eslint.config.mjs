import { recommendedJavascript } from '@nextcloud/eslint-config'

// Nextcloud's ESLint config as shipped (rule 13 of «Estándares de código»): its code style, Vue 3, and JavaScript in
// .vue files. The theme check is the shared style check (ci.yml's job style).
export default [
	{
		ignores: [
			// aps-common's synced copy (the Makefile's aps-sync): the drift check compares it with aps-common's main.
			'src/aps/',
			// Workflow scripts export their meta and end in a top-level return, a pair no sourceType of ESLint's parser accepts.
			'.claude/workflows/',
		],
	},
	...recommendedJavascript,
	{
		files: ['src/**/*.{js,vue}'],
		// The preset declares the browser's globals. __webpack_public_path__ is webpack's free variable, assigned once in
		// main.js so the Maki chunk resolves from apps/ or custom_apps/.
		languageOptions: {
			globals: {
				OC: 'readonly',
				__webpack_public_path__: 'writable',
				// `process.env.NODE_ENV` only: webpack substitutes it at build time.
				process: 'readonly',
			},
		},
		rules: {
			// A rule with teeth, named so that no preset change drops it: `listFor` was called in App.vue with no
			// import, threw inside a computed and took the whole Datos column down, past a green build and three green
			// suites.
			'no-undef': 'error',
			// FeatureDetail edits the draft App.vue owns, in place and on purpose: the sidebar edits one record at a
			// time, and copying it back and forth would add a second place for the two to disagree.
			'vue/no-mutating-props': 'off',
		},
	},
]
