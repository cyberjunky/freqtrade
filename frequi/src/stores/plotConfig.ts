import type { PlotConfig, PlotConfigStorage } from '@/types';
import { EMPTY_PLOTCONFIG } from '@/types';

const FT_PLOT_CONFIG_KEY = 'ftPlotConfig';
/** Selector entry for the active bot's own strategy plot_config - the default. */
export const STRATEGY_PLOT_CONFIG = 'strategy';

function isEmptyPlotConfig(pc: PlotConfig): boolean {
  return (
    Object.keys(pc.main_plot || {}).length === 0 && Object.keys(pc.subplots || {}).length === 0
  );
}

function migratePlotConfigs() {
  // Legacy config names
  const PLOT_CONFIG = 'ft_custom_plot_config';
  const PLOT_CONFIG_NAME = 'ft_selected_plot_config';

  const allConfigs = JSON.parse(localStorage.getItem(PLOT_CONFIG) || '{}');
  if (Object.keys(allConfigs).length > 0) {
    console.log('migrating plot configs');
    const res = {
      customPlotConfigs: allConfigs,
      plotConfigName: localStorage.getItem(PLOT_CONFIG_NAME) || 'default',
    };
    localStorage.setItem(FT_PLOT_CONFIG_KEY, JSON.stringify(res));
    localStorage.removeItem(PLOT_CONFIG);
    localStorage.removeItem(PLOT_CONFIG_NAME);
  }
}
migratePlotConfigs();

export const usePlotConfigStore = defineStore('plotConfig', {
  state: () => {
    return {
      customPlotConfigs: {} as PlotConfigStorage,
      plotConfigName: STRATEGY_PLOT_CONFIG,
      strategyDefaultApplied: false,
      isEditing: false,
      editablePlotConfig: { ...EMPTY_PLOTCONFIG } as PlotConfig,
    };
  },
  getters: {
    availablePlotConfigNames: (state) => [
      STRATEGY_PLOT_CONFIG,
      ...Object.keys(state.customPlotConfigs).filter((n) => n !== STRATEGY_PLOT_CONFIG),
    ],
    plotConfig: (state): PlotConfig => {
      if (state.isEditing) return state.editablePlotConfig;
      const own = state.customPlotConfigs[state.plotConfigName];
      // A saved config only when picked by name; otherwise each bot's own strategy config.
      if (state.plotConfigName !== STRATEGY_PLOT_CONFIG && own) return own;
      const fromStrategy = useBotStore().activeBotorUndefined?.strategyPlotConfig;
      if (fromStrategy && !isEmptyPlotConfig(fromStrategy)) return fromStrategy;
      return deepClone(EMPTY_PLOTCONFIG);
    },
    usedColumns() {
      return plotConfigColumns(this.plotConfig as unknown as PlotConfig);
    },
  },
  actions: {
    saveCustomPlotConfig(name: string, plotConfig: PlotConfig) {
      // The strategy entry is read-only: an edit of it is saved as a custom config.
      if (name === STRATEGY_PLOT_CONFIG) name = 'custom';
      // This will autosave to storage due to pinia-persist
      this.customPlotConfigs[name] = plotConfig;
      this.plotConfigName = name;
    },
    deletePlotConfig(plotConfigName: string) {
      if (plotConfigName === STRATEGY_PLOT_CONFIG) return;
      delete this.customPlotConfigs[plotConfigName];
      if (this.plotConfigName === plotConfigName) this.plotConfigName = STRATEGY_PLOT_CONFIG;
    },
    renamePlotConfig(oldName: string, newName: string) {
      if (oldName === STRATEGY_PLOT_CONFIG || newName === STRATEGY_PLOT_CONFIG) return;
      const oldConfig = this.customPlotConfigs[oldName];
      if (!oldConfig) return;
      this.customPlotConfigs[newName] = oldConfig;
      delete this.customPlotConfigs[oldName];
      this.plotConfigName = newName;
    },
    newPlotConfig(plotConfigName: string) {
      this.editablePlotConfig = deepClone(EMPTY_PLOTCONFIG);
      this.saveCustomPlotConfig(plotConfigName, this.editablePlotConfig);
      this.plotConfigName = plotConfigName;
    },

    plotConfigChanged(plotConfigName = '') {
      if (plotConfigName) {
        this.plotConfigName = plotConfigName;
      }

      if (this.isEditing) {
        const strategy = useBotStore().activeBotorUndefined?.strategyPlotConfig;
        const oldConfig =
          this.plotConfigName === STRATEGY_PLOT_CONFIG
            ? strategy
            : this.customPlotConfigs[this.plotConfigName];
        if (!oldConfig) return;
        this.editablePlotConfig = deepClone(oldConfig);
      }
    },
    duplicatePlotConfig(oldName: string, newName: string) {
      console.log(oldName, newName);
      const oldConfig = this.customPlotConfigs[oldName];
      if (!oldConfig) return;
      this.customPlotConfigs[newName] = deepClone(oldConfig);
      this.plotConfigChanged(newName);
    },
  },
  persist: {
    key: FT_PLOT_CONFIG_KEY,
    pick: ['plotConfigName', 'customPlotConfigs', 'strategyDefaultApplied'],
    afterHydrate: (context) => {
      // Once: the strategy config becomes the default, also where 'default' was selected.
      if (!context.store.strategyDefaultApplied) {
        context.store.plotConfigName = STRATEGY_PLOT_CONFIG;
        context.store.strategyDefaultApplied = true;
      }
      // Ensure default plot config exists
      if (Object.keys(context.store.customPlotConfigs).length === 0) {
        console.log('Initialized plotconfig');
        context.store.customPlotConfigs = { default: deepClone(EMPTY_PLOTCONFIG) };
      }
    },
  },
});

if (import.meta.hot) {
  import.meta.hot.accept(acceptHMRUpdate(usePlotConfigStore, import.meta.hot));
}
