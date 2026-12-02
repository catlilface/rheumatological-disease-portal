package pdf

import (
	"errors"
	"github.com/signintech/gopdf"
	"golang.org/x/image/font/gofont/goregular"
	"strings"
	"unicode"
)

func Render(lines []string) ([]byte, error) {
	var p gopdf.GoPdf
	p.Start(gopdf.Config{PageSize: *gopdf.PageSizeA4})
	if err := p.AddTTFFontData("Go", goregular.TTF); err != nil {
		return nil, err
	}
	if err := p.SetFont("Go", "", 11); err != nil {
		return nil, err
	}
	y := 810.
	size := 0
	for _, text := range lines {
		size += len(text)
		if size > 256<<10 {
			return nil, errors.New("report too large")
		}
		clean := strings.Map(func(r rune) rune {
			if unicode.IsControl(r) {
				return ' '
			}
			return r
		}, text)
		if clean == "" {
			continue
		}
		rows, err := p.SplitText(clean, 500)
		if err != nil {
			return nil, err
		}
		for _, row := range rows {
			if y > 797 {
				p.AddPage()
				y = 48
			}
			p.SetXY(44, y)
			if err := p.Text(row); err != nil {
				return nil, err
			}
			y += 15
		}
	}
	return p.GetBytesPdfReturnErr()
}
