// Standalone illustration for all sign-in methods. No session or store access.
(() => {
  class OpeningStory extends HTMLElement {
    connectedCallback() {
      if (this.childElementCount) return;
      this.innerHTML = `
        <a class="skip-demo" href="#access">Skip to account access</a>
        <a class="studio-logo" href="/models">
          <img src="/workspace-assets/studio/mark.svg" width="32" height="32" alt="">RetailOps
        </a>
        <p class="opening-line">Before the<br><em>shutters open.</em></p>
        <div class="sale-demo">
          <div class="demo-title">
            <span>Stock check demo</span>
            <span>Wool blazer &nbsp; / &nbsp; Black</span>
          </div>
          <div class="demo-flow">
            <div>
              <small>Sale</small>
              <div class="sale-controls">
                <button type="button" aria-label="Sell one fewer blazer in demo">−</button>
                <b>2 sold</b>
                <button type="button" aria-label="Sell one more blazer in demo">+</button>
              </div>
            </div>
            <div><small>Stock on hand</small><b class="balance"></b></div>
            <div><small>Reorder at 4</small><b class="action"></b></div>
          </div>
          <span class="demo-feedback" role="status"></span>
        </div>`;
      const [minus,plus] = this.querySelectorAll('button');
      let sold = 2;
      const render = () => {
        const left = 6 - sold;
        const action = left <= 4 ? 'Review order' : 'Stock OK';
        this.querySelector('.sale-controls b').textContent = sold + ' sold';
        this.querySelector('.balance').textContent = '6 → ' + left + ' left';
        this.querySelector('.action').textContent = action;
        this.querySelector('.demo-feedback').textContent = sold + ' sold. ' + left + ' left. ' + action;
        minus.setAttribute('aria-disabled', String(sold === 0));
        plus.setAttribute('aria-disabled', String(sold === 6));
      };
      const adjust = delta => {
        if (sold + delta < 0 || sold + delta > 6) return;
        sold += delta;
        render();
        if (!matchMedia('(prefers-reduced-motion: reduce)').matches) {
          this.querySelectorAll('.balance,.action').forEach((el,i) => {
            el.animate([{opacity:.45, transform:'translateY(3px)'},{opacity:1, transform:'translateY(0)'}],
              {duration:240,delay:i*85,easing:'ease-out',fill:'backwards'});
          });
        }
      };
      minus.onclick = () => adjust(-1);
      plus.onclick = () => adjust(1);
      render();
    }
  }
  customElements.define('opening-story', OpeningStory);
})();
