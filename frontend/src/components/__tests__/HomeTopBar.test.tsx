import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import { HomeTopBar } from '../homePage/HomeTopBar';

describe('HomeTopBar import actions', () => {
  it('separates manuscript import from backup restore', () => {
    const onImportNovel = vi.fn();
    const onRestoreBackup = vi.fn();

    render(
      <HomeTopBar
        totalChars={120000}
        todayChars={1800}
        dailyGoal={2000}
        onImportNovel={onImportNovel}
        onRestoreBackup={onRestoreBackup}
        restoringBackup={false}
      />,
    );

    fireEvent.click(screen.getByRole('button', { name: '导入长篇' }));
    fireEvent.click(screen.getByRole('button', { name: '恢复备份包' }));

    expect(onImportNovel).toHaveBeenCalledOnce();
    expect(onRestoreBackup).toHaveBeenCalledOnce();
  });
});
